"""Model and migration tests. They run against PostgreSQL (the production database)."""

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from flask import Flask
from sqlalchemy.exc import IntegrityError, StatementError
from sqlalchemy.orm import Session

from app.extensions import db
from app.models import (
    Change,
    ChangeType,
    ClientType,
    Disk,
    Filesystem,
    Partition,
    Partitioning,
    Request,
    RequestKind,
    Role,
    Team,
    Ticket,
    TicketEvent,
    TicketEventType,
    TicketStatus,
    User,
    VmSpec,
)

pytestmark = pytest.mark.db


def make_user(session: Session, username: str = "sales1", role: Role = Role.SALES) -> User:
    user = User(username=username, full_name=username.title(), role=role, password_hash="x")
    session.add(user)
    session.flush()
    return user


def make_request(session: Session, user: User, kind: RequestKind = RequestKind.NEW_VMS) -> Request:
    req = Request(client_name="Acme", client_type=ClientType.NEW, kind=kind, created_by=user)
    session.add(req)
    session.flush()
    return req


def test_migrations_match_models(migrated_app: Flask) -> None:
    """If this fails, a model changed without a migration: run `flask db migrate`."""
    with db.engine.connect() as conn:
        ctx = MigrationContext.configure(conn, opts={"compare_type": True})
        assert compare_metadata(ctx, db.metadata) == []


def test_full_request_roundtrip(session: Session) -> None:
    sales = make_user(session)
    req = make_request(session, sales)
    ticket = Ticket(request=req, team=Team.SYSOPS)
    vm = VmSpec(ticket=ticket, name="web-01", os="Debian 12", vcpu=4, ram_gb=8)
    disk = Disk(vm_spec=vm, position=1, size_gb=100, partitioning=Partitioning.CUSTOM)
    Partition(disk=disk, mount_point="/var", size_gb=40, filesystem=Filesystem.XFS)
    TicketEvent(ticket=ticket, actor=sales, event=TicketEventType.CREATED)
    session.add(ticket)
    session.commit()
    session.expire_all()

    loaded = session.get(Ticket, ticket.id)
    assert loaded is not None
    assert loaded.status is TicketStatus.OPEN  # database default
    assert loaded.created_at.tzinfo is not None  # timestamptz
    assert loaded.vm_specs[0].disks[0].partitions[0].mount_point == "/var"
    assert loaded.events[0].event is TicketEventType.CREATED
    assert loaded.request.created_by.username == "sales1"


def test_change_details_roundtrip(session: Session) -> None:
    req = make_request(session, make_user(session), RequestKind.MODIFY)
    ticket = Ticket(request=req, team=Team.SOC)
    Change(
        ticket=ticket,
        type=ChangeType.ACL,
        target_vm="10.0.0.5",
        details={"direction": "inbound", "port": "443/tcp", "action": "allow"},
    )
    session.add(ticket)
    session.commit()
    session.expire_all()
    assert session.get(Ticket, ticket.id).changes[0].details["port"] == "443/tcp"  # type: ignore[union-attr]


def test_usernames_are_unique_ignoring_case(session: Session) -> None:
    make_user(session, "Mo")
    with pytest.raises(IntegrityError):
        make_user(session, "mo")


def test_one_ticket_per_team_per_request(session: Session) -> None:
    req = make_request(session, make_user(session))
    session.add_all([Ticket(request=req, team=Team.NOC), Ticket(request=req, team=Team.NOC)])
    with pytest.raises(IntegrityError):
        session.flush()


@pytest.mark.parametrize(("vcpu", "ram"), [(0, 4), (129, 4), (2, 0), (2, 2049)])
def test_vm_resource_limits(session: Session, vcpu: int, ram: int) -> None:
    req = make_request(session, make_user(session))
    ticket = Ticket(request=req, team=Team.SYSOPS)
    session.add(VmSpec(ticket=ticket, name="vm", os="Debian 12", vcpu=vcpu, ram_gb=ram))
    with pytest.raises(IntegrityError):
        session.flush()


def test_duplicate_vm_name_in_a_ticket_is_rejected(session: Session) -> None:
    req = make_request(session, make_user(session))
    ticket = Ticket(request=req, team=Team.SYSOPS)
    for _ in range(2):
        VmSpec(ticket=ticket, name="same", os="Debian 12", vcpu=2, ram_gb=4)
    session.add(ticket)
    with pytest.raises(IntegrityError):
        session.flush()


def test_blank_client_name_is_rejected(session: Session) -> None:
    user = make_user(session)
    session.add(
        Request(
            client_name="   ",
            client_type=ClientType.NEW,
            kind=RequestKind.NEW_VMS,
            created_by=user,
        )
    )
    with pytest.raises(IntegrityError):
        session.flush()


def test_change_details_must_be_a_json_object(session: Session) -> None:
    req = make_request(session, make_user(session), RequestKind.MODIFY)
    ticket = Ticket(request=req, team=Team.NOC)
    Change(
        ticket=ticket, type=ChangeType.BANDWIDTH, target_vm="vm", details=["not", "an", "object"]
    )  # type: ignore[arg-type]
    session.add(ticket)
    with pytest.raises(IntegrityError):
        session.flush()


def test_invalid_enum_value_is_rejected(session: Session) -> None:
    req = make_request(session, make_user(session))
    session.add(Ticket(request=req, team="hr"))  # type: ignore[arg-type]
    with pytest.raises(StatementError):
        session.flush()


def test_user_with_tickets_cannot_be_deleted(session: Session) -> None:
    """History must keep its author: users are deactivated, never deleted."""
    user = make_user(session)
    make_request(session, user)
    session.commit()
    session.delete(user)
    with pytest.raises(IntegrityError):
        session.flush()


def test_deleting_a_request_removes_its_tickets_and_children(session: Session) -> None:
    sales = make_user(session)
    req = make_request(session, sales)
    ticket = Ticket(request=req, team=Team.SYSOPS)
    vm = VmSpec(ticket=ticket, name="vm", os="Debian 12", vcpu=2, ram_gb=4)
    Disk(vm_spec=vm, position=1, size_gb=50)
    session.add(ticket)
    session.commit()

    session.delete(req)
    session.commit()
    assert session.query(Ticket).count() == session.query(VmSpec).count() == 0
    assert session.query(Disk).count() == 0


def test_migrations_can_be_reverted_and_reapplied(migrated_app: Flask) -> None:
    from flask_migrate import downgrade, upgrade
    from sqlalchemy import inspect

    downgrade(revision="base")
    assert inspect(db.engine).get_table_names() == ["alembic_version"]
    upgrade()
    assert "tickets" in inspect(db.engine).get_table_names()
