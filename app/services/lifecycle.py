"""The ticket state machine: who may move a ticket where. Pure functions, no database."""

from __future__ import annotations

from app.models import Role, Team, TicketStatus

# What a team (or admin) may do with a ticket.
TRANSITIONS: dict[TicketStatus, frozenset[TicketStatus]] = {
    TicketStatus.OPEN: frozenset({TicketStatus.IN_PROGRESS, TicketStatus.REJECTED}),
    TicketStatus.IN_PROGRESS: frozenset({TicketStatus.DONE, TicketStatus.REJECTED}),
    TicketStatus.DONE: frozenset(),
    TicketStatus.REJECTED: frozenset(),
    TicketStatus.CANCELLED: frozenset(),
}
FINAL = frozenset({TicketStatus.DONE, TicketStatus.REJECTED, TicketStatus.CANCELLED})
# A final ticket can be re-opened, by an admin only, and the reason is recorded.
REOPENABLE = FINAL
NEEDS_COMMENT = frozenset({TicketStatus.REJECTED, TicketStatus.OPEN})

ROLE_TEAM: dict[Role, Team] = {
    Role.SYSOPS: Team.SYSOPS,
    Role.SOC: Team.SOC,
    Role.NOC: Team.NOC,
}


class TransitionError(Exception):
    """The move is not allowed. The message is safe to show."""


def team_of(role: Role) -> Team | None:
    return ROLE_TEAM.get(role)


def allowed_targets(current: TicketStatus, role: Role) -> list[TicketStatus]:
    """The statuses this role may move a ticket to, in display order."""
    if role not in ROLE_TEAM and role is not Role.ADMIN:
        return []
    targets = set(TRANSITIONS[current])
    if role is Role.ADMIN and current in REOPENABLE:
        targets.add(TicketStatus.OPEN)
    return [s for s in TicketStatus if s in targets]


def check_transition(current: TicketStatus, target: TicketStatus, role: Role, comment: str) -> None:
    if target not in allowed_targets(current, role):
        raise TransitionError(
            f"A ticket that is {current.value} cannot be moved to {target.value}."
        )
    if target in NEEDS_COMMENT and not comment.strip():
        reason = "rejecting" if target is TicketStatus.REJECTED else "re-opening"
        raise TransitionError(
            f"Write a comment when {reason} a ticket, so the other side knows why."
        )


def overall_status(statuses: list[TicketStatus], *, cancelled: bool) -> str:
    """One label for a request, from the status of its tickets."""
    if cancelled:
        return "cancelled"
    if not statuses:
        return "open"
    unique = set(statuses)
    if len(unique) == 1:
        return statuses[0].value
    if unique <= FINAL:
        return "partly done" if TicketStatus.DONE in unique else "rejected"
    if unique == {TicketStatus.OPEN}:
        return "open"
    return "in progress"
