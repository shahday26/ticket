"""Import every model here so Alembic and ``db.metadata`` see them."""

from app.models.base import Base
from app.models.enums import (
    CHANGE_TEAM,
    ChangeType,
    ClientType,
    Filesystem,
    Partitioning,
    RequestKind,
    Role,
    Team,
    TicketEventType,
    TicketStatus,
)
from app.models.request import Change, Disk, Partition, Request, Ticket, TicketEvent, VmSpec
from app.models.user import User

__all__ = [
    "CHANGE_TEAM",
    "Base",
    "Change",
    "ChangeType",
    "ClientType",
    "Disk",
    "Filesystem",
    "Partition",
    "Partitioning",
    "Request",
    "RequestKind",
    "Role",
    "Team",
    "Ticket",
    "TicketEvent",
    "TicketEventType",
    "TicketStatus",
    "User",
    "VmSpec",
]
