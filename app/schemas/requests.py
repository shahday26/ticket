"""Validation of what Sales submits. One schema per shape, strict, with clear messages.

Everything coming from the browser goes through these models before it reaches the
database; the database CHECK constraints are the second line of defence.
"""

from __future__ import annotations

import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.models import ChangeType, ClientType, Filesystem, Partitioning, RequestKind

OS_CHOICES = (
    "Ubuntu Server 22.04",
    "Ubuntu Server 24.04",
    "Debian 12",
    "RHEL 9",
    "Rocky Linux 9",
    "AlmaLinux 9",
    "CentOS Stream 9",
    "Windows Server 2019",
    "Windows Server 2022",
    "Other (describe in notes)",
)

MAX_VMS = 50
MAX_DISKS = 16
MAX_PARTITIONS = 32
MAX_CHANGES = 20

HOSTNAME_RE = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]{0,61}[A-Za-z0-9])?$")
MOUNT_RE = re.compile(r"^(/[A-Za-z0-9._/-]*|[A-Za-z]:|swap)$")

Text = Annotated[str, StringConstraints(strip_whitespace=True)]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
LongText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=5000)]


class Strict(BaseModel):
    # Unknown fields are an error: a typo in the form must not be silently dropped.
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class PartitionIn(Strict):
    mount_point: str = Field(min_length=1, max_length=128)
    size_gb: int = Field(ge=1, le=65536)
    filesystem: Filesystem

    @model_validator(mode="after")
    def _mount_point_format(self) -> PartitionIn:
        if not MOUNT_RE.match(self.mount_point):
            raise ValueError("Mount point must be a path like /var, a drive like D:, or swap")
        return self


class DiskIn(Strict):
    size_gb: int = Field(ge=1, le=65536)
    partitioning: Partitioning = Partitioning.DEFAULT
    partitions: list[PartitionIn] = Field(default_factory=list, max_length=MAX_PARTITIONS)

    @model_validator(mode="after")
    def _partitions_fit(self) -> DiskIn:
        if self.partitioning is Partitioning.DEFAULT:
            if self.partitions:
                raise ValueError("Default partitioning cannot have custom partitions")
            return self
        if not self.partitions:
            raise ValueError("Custom partitioning needs at least one partition")
        mounts = [p.mount_point.lower() for p in self.partitions]
        if len(set(mounts)) != len(mounts):
            raise ValueError("Each mount point can be used once per disk")
        total = sum(p.size_gb for p in self.partitions)
        if total > self.size_gb:
            raise ValueError(
                f"Partitions add up to {total} GB, more than the {self.size_gb} GB disk"
            )
        return self


class VmIn(Strict):
    name: str = Field(min_length=1, max_length=63)
    os: Literal[OS_CHOICES]  # type: ignore[valid-type]
    vcpu: int = Field(ge=1, le=128)
    ram_gb: int = Field(ge=1, le=2048)
    notes: LongText = ""
    disks: list[DiskIn] = Field(min_length=1, max_length=MAX_DISKS)

    @model_validator(mode="after")
    def _name_format(self) -> VmIn:
        if not HOSTNAME_RE.match(self.name):
            raise ValueError(
                "VM name: letters, digits, dots and dashes; start and end with a letter or digit"
            )
        return self


class ResourcesChange(Strict):
    type: Literal[ChangeType.RESOURCES]
    target_vm: ShortText
    vcpu: int | None = Field(default=None, ge=1, le=128)
    ram_gb: int | None = Field(default=None, ge=1, le=2048)
    add_disk_gb: int | None = Field(default=None, ge=1, le=65536)
    details: LongText = ""

    @model_validator(mode="after")
    def _something_changes(self) -> ResourcesChange:
        if (
            self.vcpu is None
            and self.ram_gb is None
            and self.add_disk_gb is None
            and not self.details
        ):
            raise ValueError("Enter a new vCPU, RAM, an extra disk, or describe the change")
        return self


class AclChange(Strict):
    type: Literal[ChangeType.ACL]
    target_vm: ShortText
    direction: Literal["inbound", "outbound"]
    source: ShortText
    destination: ShortText
    port_protocol: ShortText
    action: Literal["allow", "deny"]
    details: LongText = ""


class BandwidthChange(Strict):
    type: Literal[ChangeType.BANDWIDTH]
    target_vm: ShortText
    mbps: int = Field(ge=1, le=100_000)
    details: LongText = ""


Change = Annotated[ResourcesChange | AclChange | BandwidthChange, Field(discriminator="type")]


class CreateRequestIn(Strict):
    client_name: ShortText
    client_type: ClientType
    kind: RequestKind
    notes: LongText = ""
    vms: list[VmIn] = Field(default_factory=list, max_length=MAX_VMS)
    changes: list[Change] = Field(default_factory=list, max_length=MAX_CHANGES)

    @model_validator(mode="after")
    def _shape_matches_kind(self) -> CreateRequestIn:
        if self.kind is RequestKind.NEW_VMS:
            if not self.vms:
                raise ValueError("Add at least one VM")
            if self.changes:
                raise ValueError("A request for new VMs cannot contain changes")
            names = [v.name.lower() for v in self.vms]
            if len(set(names)) != len(names):
                raise ValueError("Every VM needs a unique name")
        else:
            if self.client_type is not ClientType.EXISTING:
                raise ValueError("Only an existing client can have VMs modified")
            if not self.changes:
                raise ValueError("Add at least one change")
            if self.vms:
                raise ValueError("A modification request cannot contain new VMs")
        return self
