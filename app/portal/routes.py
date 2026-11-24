"""Pages for Sales (create and follow requests) and for the teams (queue and tickets)."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from flask import (
    Blueprint,
    Flask,
    abort,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_login import current_user
from pydantic import ValidationError
from werkzeug.wrappers import Response

from app.auth.decorators import roles_required
from app.models import Role, Team, Ticket, TicketStatus, User
from app.portal.forms import AssignForm, CancelForm, CommentForm, StatusForm
from app.schemas.requests import OS_CHOICES, CreateRequestIn
from app.services import access, intake, lifecycle, tickets

bp = Blueprint("portal", __name__)

SALES = (Role.SALES, Role.ADMIN)
TEAMS = (Role.SYSOPS, Role.SOC, Role.NOC, Role.ADMIN)


def me() -> User:
    return current_user._get_current_object()  # type: ignore[no-any-return]


def page_number() -> int:
    return max(request.args.get("page", 1, type=int) or 1, 1)


# ---------------------------------------------------------------- home


@bp.get("/")
def home() -> str:
    user = me()
    return render_template("index.html", counts=tickets.open_counts(user))


# ---------------------------------------------------------------- Sales


@bp.get("/requests")
@roles_required(*SALES)
def request_list() -> str:
    return render_template("portal/requests.html", page=intake.list_requests(me(), page_number()))


@bp.get("/requests/new")
@roles_required(*SALES)
def request_new() -> str:
    return render_template("portal/request_new.html", os_choices=OS_CHOICES)


def _error_label(loc: tuple[int | str, ...]) -> str:
    """Turn a Pydantic error location into words: ('vms', 0, 'disks', 1, 'size_gb') ->
    'VM 1, disk 2, size gb'."""
    skip = {"resources", "acl", "bandwidth"}  # union tags
    nouns = {"vms": "VM", "disks": "disk", "partitions": "partition", "changes": "change"}
    parts: list[str] = []
    i = 0
    while i < len(loc):
        part = loc[i]
        if (
            isinstance(part, str)
            and part in nouns
            and i + 1 < len(loc)
            and isinstance(loc[i + 1], int)
        ):
            parts.append(f"{nouns[part]} {int(loc[i + 1]) + 1}")
            i += 2
            continue
        if isinstance(part, str) and part not in skip and part != "__root__":
            parts.append(part.replace("_", " "))
        i += 1
    return ", ".join(parts)


def validation_errors(exc: ValidationError) -> list[dict[str, str]]:
    out = []
    for err in exc.errors():
        message = str(err["msg"]).removeprefix("Value error, ")
        out.append({"where": _error_label(err["loc"]), "message": message})
    return out


@bp.post("/requests")
@roles_required(*SALES)
def request_create() -> tuple[Response, int]:
    payload: Any = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(errors=[{"where": "", "message": "Send the request as a JSON object."}]), 400
    try:
        data = CreateRequestIn.model_validate(payload)
    except ValidationError as exc:
        return jsonify(errors=validation_errors(exc)), 422
    created = intake.create_request(me(), data)
    return jsonify(id=created.id, url=url_for("portal.request_detail", request_id=created.id)), 201


@bp.get("/requests/<int:request_id>")
@roles_required(*SALES)
def request_detail(request_id: int) -> str:
    found = intake.get_request(me(), request_id)
    if found is None:
        abort(404)
    return render_template(
        "portal/request_detail.html",
        req=found,
        overall=lifecycle.overall_status(
            [t.status for t in found.tickets], cancelled=bool(found.cancelled_at)
        ),
        can_cancel=intake.can_cancel(me(), found),
        cancel_form=CancelForm(),
    )


@bp.post("/requests/<int:request_id>/cancel")
@roles_required(*SALES)
def request_cancel(request_id: int) -> Response:
    form = CancelForm()
    if form.validate_on_submit():
        try:
            intake.cancel_request(me(), request_id, form.comment.data or "")
        except intake.IntakeError as exc:
            flash(str(exc), "error")
        else:
            flash("The request was cancelled.", "info")
    else:
        flash("Could not cancel the request.", "error")
    return redirect(url_for("portal.request_detail", request_id=request_id))


# ---------------------------------------------------------------- Teams


@bp.get("/queue")
@roles_required(*TEAMS)
def queue() -> str:
    args = request.args
    status = _parse_enum(TicketStatus, args.get("status"))
    team = _parse_enum(Team, args.get("team"))
    page = tickets.queue(
        me(),
        page=page_number(),
        status=status,
        mine=args.get("mine") == "1",
        team=team,
        search=args.get("q", "")[:100],
        only_active=args.get("all") != "1",
    )
    return render_template(
        "portal/queue.html",
        page=page,
        filters={
            "status": status.value if status else "",
            "team": team.value if team else "",
            "mine": args.get("mine") == "1",
            "all": args.get("all") == "1",
            "q": args.get("q", "")[:100],
        },
        statuses=list(TicketStatus),
        teams=list(Team),
    )


def _parse_enum[E: (TicketStatus, Team)](enum_cls: type[E], raw: str | None) -> E | None:
    try:
        return enum_cls(raw) if raw else None
    except ValueError:
        return None


# ---------------------------------------------------------------- Tickets (all who can see them)


def _ticket_or_404(ticket_id: int) -> Ticket:
    found = tickets.get_ticket(me(), ticket_id)
    if found is None:
        abort(404)
    return found


@bp.get("/tickets/<int:ticket_id>")
def ticket_detail(ticket_id: int) -> str:
    return _render_ticket(_ticket_or_404(ticket_id))


def _render_ticket(
    ticket: Ticket,
    *,
    status_form: StatusForm | None = None,
    comment_form: CommentForm | None = None,
) -> str:
    user = me()
    can_work = access.can_work_ticket(user, ticket)
    targets = lifecycle.allowed_targets(ticket.status, user.role) if can_work else []
    status_form = status_form or StatusForm()
    status_form.status.choices = [(s.value, s.value.replace("_", " ")) for s in targets]
    assign_form = AssignForm()
    members = tickets.assignable_users(ticket) if can_work else []
    assign_form.assignee.choices = [("", "Unassigned")] + [(str(m.id), m.username) for m in members]
    assign_form.assignee.data = str(ticket.assignee_id) if ticket.assignee_id else ""
    return render_template(
        "portal/ticket.html",
        ticket=ticket,
        can_work=can_work,
        targets=targets,
        status_form=status_form,
        assign_form=assign_form,
        comment_form=comment_form or CommentForm(),
        final=ticket.status in lifecycle.FINAL,
    )


@bp.post("/tickets/<int:ticket_id>/status")
@roles_required(*TEAMS)
def ticket_status(ticket_id: int) -> str | Response:
    ticket = _ticket_or_404(ticket_id)
    form = StatusForm()
    form.status.choices = [
        (s.value, s.value) for s in lifecycle.allowed_targets(ticket.status, me().role)
    ]
    if form.validate_on_submit():
        try:
            tickets.change_status(
                me(), ticket_id, TicketStatus(form.status.data), form.comment.data or ""
            )
        except tickets.TicketError as exc:
            flash(str(exc), "error")
        else:
            flash("Ticket updated.", "info")
            return redirect(url_for("portal.ticket_detail", ticket_id=ticket_id))
    else:
        flash("Choose a valid status.", "error")
    return redirect(url_for("portal.ticket_detail", ticket_id=ticket_id))


@bp.post("/tickets/<int:ticket_id>/assign")
@roles_required(*TEAMS)
def ticket_assign(ticket_id: int) -> Response:
    ticket = _ticket_or_404(ticket_id)
    form = AssignForm()
    form.assignee.choices = [("", "")] + [
        (str(m.id), m.username) for m in tickets.assignable_users(ticket)
    ]
    if form.validate_on_submit():
        raw = form.assignee.data or ""
        try:
            tickets.assign(me(), ticket_id, int(raw) if raw else None)
        except tickets.TicketError as exc:
            flash(str(exc), "error")
        else:
            flash("Assignment saved.", "info")
    else:
        flash("Choose an active member of the team.", "error")
    return redirect(url_for("portal.ticket_detail", ticket_id=ticket_id))


@bp.post("/tickets/<int:ticket_id>/comment")
def ticket_comment(ticket_id: int) -> Response:
    _ticket_or_404(ticket_id)
    form = CommentForm()
    if form.validate_on_submit():
        try:
            tickets.add_comment(me(), ticket_id, form.text.data or "")
        except tickets.TicketError as exc:
            flash(str(exc), "error")
        else:
            flash("Comment added.", "info")
    else:
        flash("The comment is too long.", "error")
    return redirect(url_for("portal.ticket_detail", ticket_id=ticket_id))


def pretty(value: object) -> str:
    return str(value).replace("_", " ").capitalize()


def when(value: datetime | None) -> str:
    return value.strftime("%Y-%m-%d %H:%M UTC") if value else ""


def register(app: Flask) -> None:
    app.register_blueprint(bp)
    app.add_template_filter(pretty, "pretty")
    app.add_template_filter(when, "when")
