"""Working on tickets (the team side): queue, status, assignment, comments."""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from flask_sqlalchemy.pagination import Pagination
from sqlalchemy import func, select
from sqlalchemy.orm import selectinload

from app.extensions import db
from app.models import (
    Request,
    Role,
    Team,
    Ticket,
    TicketEvent,
    TicketEventType,
    TicketStatus,
    User,
    VmSpec,
)
from app.services import access, lifecycle
from app.services.intake import PER_PAGE

log = logging.getLogger(__name__)
MAX_COMMENT = 5000


class TicketError(Exception):
    """A rule was broken. The message is safe to show."""


def queue(
    user: User,
    *,
    page: int = 1,
    status: TicketStatus | None = None,
    mine: bool = False,
    team: Team | None = None,
    search: str = "",
    only_active: bool = True,
) -> Pagination:
    """Tickets for the work queue. By default finished tickets are hidden."""
    stmt = access.visible_tickets(user)
    if user.role is not Role.SALES:  # for Sales, visible_tickets already joined Request
        stmt = stmt.join(Request, Ticket.request_id == Request.id)
    if status is not None:
        stmt = stmt.where(Ticket.status == status)
    elif only_active:
        stmt = stmt.where(Ticket.status.in_([TicketStatus.OPEN, TicketStatus.IN_PROGRESS]))
    if mine:
        stmt = stmt.where(Ticket.assignee_id == user.id)
    if team is not None and user.role is Role.ADMIN:
        stmt = stmt.where(Ticket.team == team)
    if search.strip():
        escaped = search.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        stmt = stmt.where(Request.client_name.ilike(f"%{escaped}%", escape="\\"))
    stmt = stmt.options(selectinload(Ticket.request), selectinload(Ticket.assignee)).order_by(
        Ticket.created_at.asc(), Ticket.id.asc()
    )
    return db.paginate(stmt, page=page, per_page=PER_PAGE, error_out=False)


def get_ticket(user: User, ticket_id: int) -> Ticket | None:
    """The ticket, or ``None`` if it does not exist or this user may not see it."""
    return db.session.scalar(
        access.visible_tickets(user)
        .where(Ticket.id == ticket_id)
        .options(
            selectinload(Ticket.request).selectinload(Request.created_by),
            selectinload(Ticket.vm_specs).selectinload(VmSpec.disks),
            selectinload(Ticket.changes),
            selectinload(Ticket.events).selectinload(TicketEvent.actor),
            selectinload(Ticket.assignee),
        )
    )


def _locked(user: User, ticket_id: int) -> Ticket:
    ticket = get_ticket(user, ticket_id)
    if ticket is None:
        raise TicketError("Ticket not found.")
    db.session.refresh(ticket, with_for_update=True)
    return ticket


def _touch(ticket: Ticket) -> None:
    ticket.updated_at = datetime.now(UTC)


def change_status(user: User, ticket_id: int, target: TicketStatus, comment: str) -> Ticket:
    ticket = _locked(user, ticket_id)
    if not access.can_work_ticket(user, ticket):
        raise TicketError("Only the owning team can change this ticket.")
    comment = comment.strip()[:MAX_COMMENT]
    try:
        lifecycle.check_transition(ticket.status, target, user.role, comment)
    except lifecycle.TransitionError as exc:
        raise TicketError(str(exc)) from exc
    ticket.events.append(
        TicketEvent(
            actor=user,
            event=TicketEventType.STATUS_CHANGED,
            from_status=ticket.status,
            to_status=target,
            comment=comment,
        )
    )
    ticket.status = target
    _touch(ticket)
    db.session.commit()
    log.info("ticket %s -> %s by=%r", ticket.id, target.value, user.username)
    return ticket


def assignable_users(ticket: Ticket) -> list[User]:
    """Active members of the ticket's team."""
    role = Role(ticket.team.value)
    return list(
        db.session.scalars(
            select(User)
            .where(User.role == role, User.is_active)
            .order_by(func.lower(User.username))
        )
    )


def assign(user: User, ticket_id: int, assignee_id: int | None) -> Ticket:
    """Assign the ticket to a member of its team, or clear the assignment (``None``)."""
    ticket = _locked(user, ticket_id)
    if not access.can_work_ticket(user, ticket):
        raise TicketError("Only the owning team can assign this ticket.")
    if ticket.status in lifecycle.FINAL:
        raise TicketError("This ticket is finished; re-open it before assigning.")
    assignee: User | None = None
    if assignee_id is not None:
        assignee = db.session.get(User, assignee_id)
        if assignee is None or assignee not in assignable_users(ticket):
            raise TicketError("Choose an active member of the team.")
    if (ticket.assignee_id or None) == (assignee.id if assignee else None):
        return ticket
    comment = f"Assigned to {assignee.username}" if assignee else "Assignment removed"
    ticket.events.append(TicketEvent(actor=user, event=TicketEventType.ASSIGNED, comment=comment))
    ticket.assignee = assignee
    _touch(ticket)
    db.session.commit()
    return ticket


def add_comment(user: User, ticket_id: int, text: str) -> Ticket:
    ticket = _locked(user, ticket_id)
    text = text.strip()
    if not text:
        raise TicketError("Write something first.")
    if len(text) > MAX_COMMENT:
        raise TicketError(f"Comments are limited to {MAX_COMMENT} characters.")
    ticket.events.append(TicketEvent(actor=user, event=TicketEventType.COMMENTED, comment=text))
    _touch(ticket)
    db.session.commit()
    return ticket


def open_counts(user: User) -> dict[TicketStatus, int]:
    """Number of tickets per status in this user's queue (for the home page)."""
    rows = db.session.execute(
        select(Ticket.status, func.count())
        .where(Ticket.id.in_(access.visible_tickets(user).with_only_columns(Ticket.id)))
        .group_by(Ticket.status)
    ).all()
    return {status: count for status, count in rows}
