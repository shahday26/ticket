"""Fixed vocabularies used by the models. Stored as text with a CHECK constraint."""

from enum import StrEnum


class Role(StrEnum):
    SALES = "sales"
    SYSOPS = "sysops"
    SOC = "soc"
    NOC = "noc"
    ADMIN = "admin"


class Team(StrEnum):
    """The IT teams that own tickets. A user with the matching role works that team's queue."""

    SYSOPS = "sysops"
    SOC = "soc"
    NOC = "noc"


class ClientType(StrEnum):
    NEW = "new"
    EXISTING = "existing"


class RequestKind(StrEnum):
    NEW_VMS = "new_vms"
    MODIFY = "modify"


class TicketStatus(StrEnum):
    OPEN = "open"
    IN_PROGRESS = "in_progress"
    DONE = "done"
    REJECTED = "rejected"
    CANCELLED = "cancelled"


class Partitioning(StrEnum):
    DEFAULT = "default"
    CUSTOM = "custom"


class Filesystem(StrEnum):
    EXT4 = "ext4"
    XFS = "xfs"
    SWAP = "swap"
    NTFS = "ntfs"


class ChangeType(StrEnum):
    RESOURCES = "resources"
    ACL = "acl"
    BANDWIDTH = "bandwidth"


class TicketEventType(StrEnum):
    CREATED = "created"
    STATUS_CHANGED = "status_changed"
    ASSIGNED = "assigned"
    COMMENTED = "commented"
    CANCELLED = "cancelled"


# Which team handles which kind of change (used by the routing service in Phase 4).
CHANGE_TEAM: dict[ChangeType, Team] = {
    ChangeType.RESOURCES: Team.SYSOPS,
    ChangeType.ACL: Team.SOC,
    ChangeType.BANDWIDTH: Team.NOC,
}
