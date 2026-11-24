import pytest

from app.models import Role, TicketStatus
from app.services import lifecycle

S = TicketStatus


@pytest.mark.parametrize("role", [Role.SYSOPS, Role.SOC, Role.NOC])
def test_team_transitions(role: Role) -> None:
    assert lifecycle.allowed_targets(S.OPEN, role) == [S.IN_PROGRESS, S.REJECTED]
    assert lifecycle.allowed_targets(S.IN_PROGRESS, role) == [S.DONE, S.REJECTED]
    for final in (S.DONE, S.REJECTED, S.CANCELLED):
        assert lifecycle.allowed_targets(final, role) == []


def test_sales_cannot_move_tickets() -> None:
    for status in S:
        assert lifecycle.allowed_targets(status, Role.SALES) == []


def test_only_admin_can_reopen_finished_tickets() -> None:
    for final in (S.DONE, S.REJECTED, S.CANCELLED):
        assert lifecycle.allowed_targets(final, Role.ADMIN) == [S.OPEN]
        assert S.OPEN not in lifecycle.allowed_targets(final, Role.SYSOPS)
    assert S.OPEN not in lifecycle.allowed_targets(S.IN_PROGRESS, Role.ADMIN)


def test_nobody_can_cancel_through_the_status_form() -> None:
    for status in S:
        for role in Role:
            assert S.CANCELLED not in lifecycle.allowed_targets(status, role)


def test_rejecting_and_reopening_need_a_comment() -> None:
    with pytest.raises(lifecycle.TransitionError, match="comment"):
        lifecycle.check_transition(S.OPEN, S.REJECTED, Role.SYSOPS, "  ")
    with pytest.raises(lifecycle.TransitionError, match="comment"):
        lifecycle.check_transition(S.DONE, S.OPEN, Role.ADMIN, "")
    lifecycle.check_transition(S.OPEN, S.REJECTED, Role.SYSOPS, "No capacity")
    lifecycle.check_transition(S.OPEN, S.IN_PROGRESS, Role.SYSOPS, "")


def test_invalid_transition_is_refused() -> None:
    with pytest.raises(lifecycle.TransitionError):
        lifecycle.check_transition(S.OPEN, S.DONE, Role.SYSOPS, "skip ahead")
    with pytest.raises(lifecycle.TransitionError):
        lifecycle.check_transition(S.DONE, S.IN_PROGRESS, Role.SYSOPS, "again")


@pytest.mark.parametrize(
    ("statuses", "cancelled", "expected"),
    [
        ([S.OPEN, S.OPEN], False, "open"),
        ([S.DONE], False, "done"),
        ([S.DONE, S.DONE], False, "done"),
        ([S.DONE, S.REJECTED], False, "partly done"),
        ([S.REJECTED, S.REJECTED], False, "rejected"),
        ([S.DONE, S.OPEN], False, "in progress"),
        ([S.IN_PROGRESS, S.OPEN], False, "in progress"),
        ([S.CANCELLED, S.CANCELLED], True, "cancelled"),
        ([], False, "open"),
    ],
)
def test_overall_status(statuses: list[TicketStatus], cancelled: bool, expected: str) -> None:
    assert lifecycle.overall_status(statuses, cancelled=cancelled) == expected
