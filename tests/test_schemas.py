import copy
from typing import Any

import pytest
from pydantic import ValidationError

from app.schemas.requests import CreateRequestIn

VM: dict[str, Any] = {
    "name": "web-01",
    "os": "Debian 12",
    "vcpu": 4,
    "ram_gb": 8,
    "disks": [{"size_gb": 100}],
}
NEW_VMS: dict[str, Any] = {
    "client_name": "Acme",
    "client_type": "new",
    "kind": "new_vms",
    "vms": [VM],
}
MODIFY: dict[str, Any] = {
    "client_name": "Acme",
    "client_type": "existing",
    "kind": "modify",
    "changes": [{"type": "resources", "target_vm": "web-01", "vcpu": 8}],
}


def with_(base: dict[str, Any], **changes: Any) -> dict[str, Any]:
    out = copy.deepcopy(base)
    out.update(changes)
    return out


def vm_with(**changes: Any) -> dict[str, Any]:
    return with_(NEW_VMS, vms=[{**copy.deepcopy(VM), **changes}])


def test_valid_new_vms_request() -> None:
    parsed = CreateRequestIn.model_validate(NEW_VMS)
    assert parsed.vms[0].disks[0].partitions == []
    assert parsed.client_name == "Acme"


def test_valid_modify_request_with_every_change_type() -> None:
    parsed = CreateRequestIn.model_validate(
        with_(
            MODIFY,
            changes=[
                {"type": "resources", "target_vm": "web-01", "add_disk_gb": 50},
                {
                    "type": "acl",
                    "target_vm": "10.0.0.5",
                    "direction": "inbound",
                    "source": "any",
                    "destination": "10.0.0.5",
                    "port_protocol": "443/tcp",
                    "action": "allow",
                },
                {"type": "bandwidth", "target_vm": "web-01", "mbps": 500},
            ],
        )
    )
    assert [c.type.value for c in parsed.changes] == ["resources", "acl", "bandwidth"]


def test_text_is_trimmed() -> None:
    parsed = CreateRequestIn.model_validate(with_(NEW_VMS, client_name="  Acme  "))
    assert parsed.client_name == "Acme"


@pytest.mark.parametrize(
    "payload",
    [
        with_(NEW_VMS, client_name="   "),
        with_(NEW_VMS, client_name="x" * 201),
        with_(NEW_VMS, vms=[]),
        with_(NEW_VMS, unexpected="field"),
        with_(NEW_VMS, kind="other"),
        with_(NEW_VMS, notes="x" * 5001),
        with_(NEW_VMS, changes=MODIFY["changes"]),  # new VMs request cannot carry changes
        with_(NEW_VMS, vms=[VM, {**VM, "name": "WEB-01"}]),  # names are unique, ignoring case
        vm_with(name=""),
        vm_with(name="-bad"),
        vm_with(name="has space"),
        vm_with(name="x" * 64),
        vm_with(os="TempleOS"),
        vm_with(vcpu=0),
        vm_with(vcpu=129),
        vm_with(vcpu="two"),
        vm_with(vcpu=2.5),
        vm_with(ram_gb=0),
        vm_with(ram_gb=2049),
        vm_with(disks=[]),
        vm_with(disks=[{"size_gb": 0}]),
        vm_with(disks=[{"size_gb": -5}]),
        vm_with(disks=[{"size_gb": 10, "extra": 1}]),
        vm_with(disks=[{"size_gb": 100, "partitioning": "custom"}]),  # needs partitions
        vm_with(  # partitions on a default-partitioned disk
            disks=[
                {
                    "size_gb": 100,
                    "partitions": [{"mount_point": "/", "size_gb": 10, "filesystem": "ext4"}],
                }
            ]
        ),
        vm_with(  # partitions bigger than the disk
            disks=[
                {
                    "size_gb": 50,
                    "partitioning": "custom",
                    "partitions": [
                        {"mount_point": "/", "size_gb": 30, "filesystem": "ext4"},
                        {"mount_point": "/var", "size_gb": 30, "filesystem": "xfs"},
                    ],
                }
            ]
        ),
        vm_with(  # same mount point twice
            disks=[
                {
                    "size_gb": 100,
                    "partitioning": "custom",
                    "partitions": [
                        {"mount_point": "/var", "size_gb": 10, "filesystem": "ext4"},
                        {"mount_point": "/VAR", "size_gb": 10, "filesystem": "ext4"},
                    ],
                }
            ]
        ),
        vm_with(
            disks=[
                {
                    "size_gb": 100,
                    "partitioning": "custom",
                    "partitions": [{"mount_point": "var", "size_gb": 10, "filesystem": "ext4"}],
                }
            ]
        ),
        vm_with(
            disks=[
                {
                    "size_gb": 100,
                    "partitioning": "custom",
                    "partitions": [{"mount_point": "/x", "size_gb": 10, "filesystem": "fat"}],
                }
            ]
        ),
        with_(MODIFY, client_type="new"),  # only existing clients can have VMs modified
        with_(MODIFY, changes=[]),
        with_(MODIFY, vms=[VM]),
        with_(MODIFY, changes=[{"type": "resources", "target_vm": "x"}]),  # nothing to change
        with_(MODIFY, changes=[{"type": "resources", "target_vm": "", "vcpu": 2}]),
        with_(MODIFY, changes=[{"type": "resources", "target_vm": "x", "vcpu": 0}]),
        with_(MODIFY, changes=[{"type": "hr", "target_vm": "x"}]),
        with_(MODIFY, changes=[{"type": "bandwidth", "target_vm": "x", "mbps": 0}]),
        with_(MODIFY, changes=[{"type": "bandwidth", "target_vm": "x"}]),
        with_(
            MODIFY,
            changes=[
                {
                    "type": "acl",
                    "target_vm": "x",
                    "direction": "sideways",
                    "source": "a",
                    "destination": "b",
                    "port_protocol": "1",
                    "action": "allow",
                }
            ],
        ),
        with_(
            MODIFY,
            changes=[
                {
                    "type": "acl",
                    "target_vm": "x",
                    "direction": "inbound",
                    "source": "a",
                    "destination": "b",
                    "port_protocol": "1",
                    "action": "allow",
                    "mbps": 5,
                }
            ],
        ),  # field from another change type
    ],
)
def test_invalid_requests_are_rejected(payload: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        CreateRequestIn.model_validate(payload)


def test_limits_on_number_of_items() -> None:
    too_many_vms = with_(NEW_VMS, vms=[{**VM, "name": f"vm-{i}"} for i in range(51)])
    with pytest.raises(ValidationError):
        CreateRequestIn.model_validate(too_many_vms)
    too_many_disks = vm_with(disks=[{"size_gb": 10}] * 17)
    with pytest.raises(ValidationError):
        CreateRequestIn.model_validate(too_many_disks)


def test_valid_custom_partitions() -> None:
    parsed = CreateRequestIn.model_validate(
        vm_with(
            disks=[
                {
                    "size_gb": 100,
                    "partitioning": "custom",
                    "partitions": [
                        {"mount_point": "/", "size_gb": 40, "filesystem": "ext4"},
                        {"mount_point": "/var", "size_gb": 59, "filesystem": "xfs"},
                        {"mount_point": "D:", "size_gb": 0 + 1, "filesystem": "ntfs"},
                    ],
                }
            ]
        )
    )
    assert len(parsed.vms[0].disks[0].partitions) == 3
