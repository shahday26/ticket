"""Creating, listing and cancelling requests (the Sales side)."""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from flask_sqlalchemy.pagination import Pagination
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.extensions import db
from app.models import (
    CHANGE_TEAM,
    Change,
    Disk,
    Partition,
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
from app.schemas.requests import AclChange, BandwidthChange, CreateRequestIn, ResourcesChange
from app.services import access

log = logging.getLogger(__name__)
PER_PAGE = 25


class IntakeError(Exception):
    """A rule was broken. The message is safe to show."""


def _change_details(change: ResourcesChange | AclChange | BandwidthChange) -> dict[str, object]:
    """Everything except the fields that have their own columns (type, target VM)."""
    fields = change.model_dump(mode="json", exclude={"type", "target_vm"}, exclude_none=True)
    return {key: value for key, value in fields.items() if value != ""}


def create_request(user: User, data: CreateRequestIn) -> Request:
    """Store a request and split it into one ticket per owning team, in one transaction."""
    if user.role not in (Role.SALES, Role.ADMIN):
        raise IntakeError("Only Sales can create requests.")

    request = Request(
        client_name=data.client_name,
        client_type=data.client_type,
        kind=data.kind,
        notes=data.notes,
        created_by=user,
    )

    if data.kind is RequestKind.NEW_VMS:
        ticket = Ticket(team=Team.SYSOPS)
        for vm in data.vms:
            spec = VmSpec(name=vm.name, os=vm.os, vcpu=vm.vcpu, ram_gb=vm.ram_gb, notes=vm.notes)
            for position, disk in enumerate(vm.disks, start=1):
                row = Disk(position=position, size_gb=disk.size_gb, partitioning=disk.partitioning)
                row.partitions = [
                    Partition(mount_point=p.mount_point, size_gb=p.size_gb, filesystem=p.filesystem)
                    for p in disk.partitions
                ]
                spec.disks.append(row)
            ticket.vm_specs.append(spec)
        tickets = [ticket]
    else:
        by_team: dict[Team, Ticket] = {}
        for change in data.changes:
            team = CHANGE_TEAM[change.type]
            ticket = by_team.setdefault(team, Ticket(team=team))
            ticket.changes.append(
                Change(
                    type=change.type, target_vm=change.target_vm, details=_change_details(change)
                )
            )
        tickets = list(by_team.values())

    for ticket in tickets:
        ticket.events.append(TicketEvent(actor=user, event=TicketEventType.CREATED))
        request.tickets.append(ticket)

    db.session.add(request)
    db.session.commit()
    log.info(
        "request created id=%s by=%r tickets=%s",
        request.id,
        user.username,
        [(t.id, t.team.value) for t in request.tickets],
    )
    return request


def list_requests(user: User, page: int) -> Pagination:
    stmt = (
        access.visible_requests(user)
        .options(selectinload(Request.tickets))
        .order_by(Request.id.desc())
    )
    return db.paginate(stmt, page=page, per_page=PER_PAGE, error_out=False)


def get_request(user: User, request_id: int) -> Request | None:
    """The request, or ``None`` if it does not exist or this user may not see it."""
    return db.session.scalar(
        access.visible_requests(user)
        .where(Request.id == request_id)
        .options(
            selectinload(Request.tickets).selectinload(Ticket.vm_specs).selectinload(VmSpec.disks),
            selectinload(Request.tickets).selectinload(Ticket.changes),
            selectinload(Request.tickets)
            .selectinload(Ticket.events)
            .selectinload(TicketEvent.actor),
            selectinload(Request.tickets).selectinload(Ticket.assignee),
        )
    )


def can_cancel(user: User, request: Request) -> bool:
    if request.cancelled_at is not None or not request.tickets:
        return False
    if user.role is not Role.ADMIN and request.created_by_id != user.id:
        return False
    if user.role not in (Role.SALES, Role.ADMIN):
        return False
    # Once a team started working, the team decides (it can reject with a reason).
    return all(t.status is TicketStatus.OPEN for t in request.tickets)


def cancel_request(user: User, request_id: int, comment: str = "") -> Request:
    request = db.session.scalar(
        select(Request)
        .where(Request.id == request_id)
        .options(selectinload(Request.tickets))
        .with_for_update()
    )
    if request is None or (user.role is not Role.ADMIN and request.created_by_id != user.id):
        raise IntakeError("Request not found.")
    if request.cancelled_at is not None:
        raise IntakeError("This request is already cancelled.")
    if not can_cancel(user, request):
        raise IntakeError(
            "A team already started on this request, so it cannot be cancelled. "
            "Add a comment instead."
        )
    for ticket in request.tickets:
        ticket.events.append(
            TicketEvent(
                actor=user,
                event=TicketEventType.CANCELLED,
                from_status=ticket.status,
                to_status=TicketStatus.CANCELLED,
                comment=comment.strip(),
            )
        )
        ticket.status = TicketStatus.CANCELLED
    request.cancelled_at = datetime.now(UTC)
    db.session.commit()
    log.info("request cancelled id=%s by=%r", request.id, user.username)
    return request
