from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, enum_column, utc_now_column
from app.models.enums import (
    ChangeType,
    ClientType,
    Filesystem,
    Partitioning,
    RequestKind,
    Team,
    TicketEventType,
    TicketStatus,
)
from app.models.user import User


class Request(Base):
    """What Sales asked for. It is split into one :class:`Ticket` per owning team."""

    __tablename__ = "requests"

    id: Mapped[int] = mapped_column(primary_key=True)
    client_name: Mapped[str] = mapped_column(String(200))
    client_type: Mapped[ClientType] = mapped_column(enum_column(ClientType, "client_type"))
    kind: Mapped[RequestKind] = mapped_column(enum_column(RequestKind, "request_kind"))
    notes: Mapped[str] = mapped_column(Text, server_default="")
    created_by_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    created_at: Mapped[datetime] = utc_now_column()
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    created_by: Mapped[User] = relationship()
    tickets: Mapped[list[Ticket]] = relationship(
        back_populates="request", cascade="all, delete-orphan", order_by="Ticket.id"
    )

    __table_args__ = (
        CheckConstraint("btrim(client_name) <> ''", name="client_name_not_blank"),
        Index("ix_requests_created_by_id", "created_by_id"),
        Index("ix_requests_client_name", "client_name"),
    )


class Ticket(Base):
    """The part of a request that one team has to deal with."""

    __tablename__ = "tickets"

    id: Mapped[int] = mapped_column(primary_key=True)
    request_id: Mapped[int] = mapped_column(ForeignKey("requests.id", ondelete="CASCADE"))
    team: Mapped[Team] = mapped_column(enum_column(Team, "team"))
    status: Mapped[TicketStatus] = mapped_column(
        enum_column(TicketStatus, "ticket_status"), server_default=TicketStatus.OPEN.value
    )
    assignee_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = utc_now_column()
    updated_at: Mapped[datetime] = utc_now_column(onupdate=True)

    request: Mapped[Request] = relationship(back_populates="tickets")
    assignee: Mapped[User | None] = relationship()
    vm_specs: Mapped[list[VmSpec]] = relationship(
        back_populates="ticket", cascade="all, delete-orphan", order_by="VmSpec.id"
    )
    changes: Mapped[list[Change]] = relationship(
        back_populates="ticket", cascade="all, delete-orphan", order_by="Change.id"
    )
    events: Mapped[list[TicketEvent]] = relationship(
        back_populates="ticket", cascade="all, delete-orphan", order_by="TicketEvent.id"
    )

    __table_args__ = (
        # One ticket per team per request.
        UniqueConstraint("request_id", "team"),
        # The team queue: "open tickets of my team".
        Index("ix_tickets_team_status", "team", "status"),
        Index("ix_tickets_assignee_id", "assignee_id"),
    )


class VmSpec(Base):
    """A VM to be created."""

    __tablename__ = "vm_specs"

    id: Mapped[int] = mapped_column(primary_key=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("tickets.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(63))
    os: Mapped[str] = mapped_column(String(64))
    vcpu: Mapped[int] = mapped_column(Integer)
    ram_gb: Mapped[int] = mapped_column(Integer)
    notes: Mapped[str] = mapped_column(Text, server_default="")

    ticket: Mapped[Ticket] = relationship(back_populates="vm_specs")
    disks: Mapped[list[Disk]] = relationship(
        back_populates="vm_spec", cascade="all, delete-orphan", order_by="Disk.position"
    )

    __table_args__ = (
        UniqueConstraint("ticket_id", "name"),
        CheckConstraint("vcpu BETWEEN 1 AND 128", name="vcpu_range"),
        CheckConstraint("ram_gb BETWEEN 1 AND 2048", name="ram_range"),
        CheckConstraint("btrim(name) <> ''", name="name_not_blank"),
    )


class Disk(Base):
    __tablename__ = "disks"

    id: Mapped[int] = mapped_column(primary_key=True)
    vm_spec_id: Mapped[int] = mapped_column(ForeignKey("vm_specs.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer)  # 1 = first disk
    size_gb: Mapped[int] = mapped_column(Integer)
    partitioning: Mapped[Partitioning] = mapped_column(
        enum_column(Partitioning, "partitioning"), server_default=Partitioning.DEFAULT.value
    )

    vm_spec: Mapped[VmSpec] = relationship(back_populates="disks")
    partitions: Mapped[list[Partition]] = relationship(
        back_populates="disk", cascade="all, delete-orphan", order_by="Partition.id"
    )

    __table_args__ = (
        UniqueConstraint("vm_spec_id", "position"),
        CheckConstraint("size_gb BETWEEN 1 AND 65536", name="size_range"),
        CheckConstraint("position >= 1", name="position_positive"),
    )


class Partition(Base):
    __tablename__ = "partitions"

    id: Mapped[int] = mapped_column(primary_key=True)
    disk_id: Mapped[int] = mapped_column(ForeignKey("disks.id", ondelete="CASCADE"))
    mount_point: Mapped[str] = mapped_column(String(128))  # "/var" or "D:"
    size_gb: Mapped[int] = mapped_column(Integer)
    filesystem: Mapped[Filesystem] = mapped_column(enum_column(Filesystem, "filesystem"))

    disk: Mapped[Disk] = relationship(back_populates="partitions")

    __table_args__ = (
        UniqueConstraint("disk_id", "mount_point"),
        CheckConstraint("size_gb BETWEEN 1 AND 65536", name="size_range"),
        CheckConstraint("btrim(mount_point) <> ''", name="mount_point_not_blank"),
    )


class Change(Base):
    """A change to an existing VM. The fields differ per type, so they are validated in
    the application (one schema per type) and stored as JSONB."""

    __tablename__ = "changes"

    id: Mapped[int] = mapped_column(primary_key=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("tickets.id", ondelete="CASCADE"))
    type: Mapped[ChangeType] = mapped_column(enum_column(ChangeType, "change_type"))
    target_vm: Mapped[str] = mapped_column(String(128))  # VM name or IP
    details: Mapped[dict[str, Any]] = mapped_column(JSONB)

    ticket: Mapped[Ticket] = relationship(back_populates="changes")

    __table_args__ = (
        CheckConstraint("btrim(target_vm) <> ''", name="target_vm_not_blank"),
        CheckConstraint("jsonb_typeof(details) = 'object'", name="details_is_object"),
        Index("ix_changes_ticket_id", "ticket_id"),
    )


class TicketEvent(Base):
    """Append-only history of a ticket: who did what, when."""

    __tablename__ = "ticket_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    ticket_id: Mapped[int] = mapped_column(ForeignKey("tickets.id", ondelete="CASCADE"))
    actor_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    at: Mapped[datetime] = utc_now_column()
    event: Mapped[TicketEventType] = mapped_column(enum_column(TicketEventType, "ticket_event"))
    from_status: Mapped[TicketStatus | None] = mapped_column(
        enum_column(TicketStatus, "event_from_status")
    )
    to_status: Mapped[TicketStatus | None] = mapped_column(
        enum_column(TicketStatus, "event_to_status")
    )
    comment: Mapped[str] = mapped_column(Text, server_default="")

    ticket: Mapped[Ticket] = relationship(back_populates="events")
    actor: Mapped[User] = relationship()

    __table_args__ = (Index("ix_ticket_events_ticket_id_at", "ticket_id", "at"),)
