"""Who can see what. Every query for requests and tickets goes through here."""

from __future__ import annotations

from sqlalchemy import Select, false, select

from app.models import Request, Role, Team, Ticket, User
from app.services.lifecycle import team_of


def visible_tickets(user: User) -> Select[Ticket]:
    """Tickets this user may see.

    admin: all. A team (sysops/soc/noc): its own tickets. sales: tickets of their own requests.
    """
    stmt = select(Ticket)
    if user.role is Role.ADMIN:
        return stmt
    team = team_of(user.role)
    if team is not None:
        return stmt.where(Ticket.team == team)
    if user.role is Role.SALES:
        return stmt.join(Request).where(Request.created_by_id == user.id)
    return stmt.where(false())


def visible_requests(user: User) -> Select[Request]:
    """Requests this user may see: admin all, sales their own (teams work on tickets)."""
    stmt = select(Request)
    if user.role is Role.ADMIN:
        return stmt
    if user.role is Role.SALES:
        return stmt.where(Request.created_by_id == user.id)
    return stmt.where(false())


def can_view_ticket(user: User, ticket: Ticket) -> bool:
    if user.role is Role.ADMIN:
        return True
    if user.role is Role.SALES:
        return ticket.request.created_by_id == user.id
    return team_of(user.role) is ticket.team


def can_work_ticket(user: User, ticket: Ticket) -> bool:
    """Change status or assignment: the owning team, or an admin."""
    if user.role is Role.ADMIN:
        return True
    return team_of(user.role) is ticket.team


def team_for_role(role: Role) -> Team | None:
    return team_of(role)
