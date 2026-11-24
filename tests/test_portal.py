"""Requests and tickets end to end: creation and routing, visibility, work on tickets."""

import json
import re
from typing import Any

import pytest
from flask import Flask
from flask.testing import FlaskClient
from flask.wrappers import Response

from app.extensions import db
from app.models import Request, Role, Team, Ticket, TicketEvent, TicketStatus
from app.schemas.requests import CreateRequestIn
from app.services import intake
from tests.helpers import login, make_user, post

pytestmark = pytest.mark.db

VM = {"name": "web-01", "os": "Debian 12", "vcpu": 4, "ram_gb": 8, "disks": [{"size_gb": 100}]}
NEW_VMS = {"client_name": "Acme", "client_type": "new", "kind": "new_vms", "vms": [VM]}
CHANGES = [
    {"type": "resources", "target_vm": "web-01", "vcpu": 8},
    {
        "type": "acl",
        "target_vm": "web-01",
        "direction": "inbound",
        "source": "any",
        "destination": "web-01",
        "port_protocol": "443/tcp",
        "action": "allow",
    },
    {"type": "bandwidth", "target_vm": "web-01", "mbps": 500},
    {"type": "resources", "target_vm": "db-01", "ram_gb": 32},
]
MODIFY = {"client_name": "Globex", "client_type": "existing", "kind": "modify", "changes": CHANGES}


def create(user: Any, payload: dict[str, Any] | None = None) -> Request:
    return intake.create_request(user, CreateRequestIn.model_validate(payload or NEW_VMS))


def csrf_meta(client: FlaskClient, path: str) -> str:
    html = client.get(path).get_data(as_text=True)
    match = re.search(r'name="csrf-token" content="([^"]+)"', html)
    assert match
    return match.group(1)


def post_json(
    client: FlaskClient,
    path: str,
    payload: Any,
    token_page: str = "/requests/new",  # noqa: S107
) -> Response:
    return client.post(
        path,
        data=json.dumps(payload),
        content_type="application/json",
        headers={"X-CSRFToken": csrf_meta(client, token_page)},
    )


def reload(model: type, pk: int) -> Any:
    db.session.expire_all()
    return db.session.get(model, pk)


@pytest.fixture
def people(session: Any) -> dict[str, Any]:
    return {
        "sales": make_user("sales1", Role.SALES),
        "sales2": make_user("sales2", Role.SALES),
        "sysops": make_user("sysops1", Role.SYSOPS),
        "sysops2": make_user("sysops2", Role.SYSOPS),
        "soc": make_user("soc1", Role.SOC),
        "noc": make_user("noc1", Role.NOC),
        "admin": make_user("admin1", Role.ADMIN),
    }


def signed_in(app: Flask, username: str) -> FlaskClient:
    client = app.test_client()
    login(client, username)
    return client


# ------------------------------------------------------------------ creating and routing


def test_new_vms_request_creates_one_sysops_ticket(
    web: FlaskClient, people: dict[str, Any]
) -> None:
    login(web, "sales1")
    resp = post_json(web, "/requests", NEW_VMS)
    assert resp.status_code == 201
    created = reload(Request, resp.get_json()["id"])
    assert resp.get_json()["url"] == f"/requests/{created.id}"
    assert [t.team for t in created.tickets] == [Team.SYSOPS]
    ticket = created.tickets[0]
    assert ticket.status is TicketStatus.OPEN
    assert ticket.vm_specs[0].name == "web-01"
    assert ticket.vm_specs[0].disks[0].size_gb == 100
    assert [e.event.value for e in ticket.events] == ["created"]
    assert created.created_by.username == "sales1"


def test_modify_request_is_split_per_team_and_linked(
    web: FlaskClient, people: dict[str, Any]
) -> None:
    login(web, "sales1")
    resp = post_json(web, "/requests", MODIFY)
    assert resp.status_code == 201
    created = reload(Request, resp.get_json()["id"])
    by_team = {t.team: t for t in created.tickets}
    assert set(by_team) == {Team.SYSOPS, Team.SOC, Team.NOC}
    assert len(by_team[Team.SYSOPS].changes) == 2  # both resource changes stay together
    assert by_team[Team.SOC].changes[0].details["port_protocol"] == "443/tcp"
    assert by_team[Team.NOC].changes[0].details == {"mbps": 500}
    assert all(t.request_id == created.id for t in created.tickets)


def test_custom_partitions_are_stored(web: FlaskClient, people: dict[str, Any]) -> None:
    login(web, "sales1")
    vm = {
        **VM,
        "disks": [
            {
                "size_gb": 100,
                "partitioning": "custom",
                "partitions": [
                    {"mount_point": "/", "size_gb": 40, "filesystem": "ext4"},
                    {"mount_point": "/var", "size_gb": 60, "filesystem": "xfs"},
                ],
            }
        ],
    }
    resp = post_json(web, "/requests", {**NEW_VMS, "vms": [vm]})
    disk = reload(Request, resp.get_json()["id"]).tickets[0].vm_specs[0].disks[0]
    assert [(p.mount_point, p.size_gb) for p in disk.partitions] == [("/", 40), ("/var", 60)]


def test_invalid_request_returns_readable_errors_and_stores_nothing(
    web: FlaskClient, people: dict[str, Any]
) -> None:
    login(web, "sales1")
    bad = {**NEW_VMS, "vms": [{**VM, "vcpu": 0, "disks": [{"size_gb": 0}]}]}
    resp = post_json(web, "/requests", bad)
    assert resp.status_code == 422
    errors = resp.get_json()["errors"]
    assert {
        "where": "VM 1, vcpu",
        "message": "Input should be greater than or equal to 1",
    } in errors
    assert any(e["where"].startswith("VM 1, disk 1") for e in errors)
    assert db.session.query(Request).count() == 0


def test_non_json_body_is_a_400(web: FlaskClient, people: dict[str, Any]) -> None:
    login(web, "sales1")
    token = csrf_meta(web, "/requests/new")
    resp = web.post("/requests", data="not json", headers={"X-CSRFToken": token})
    assert resp.status_code == 400
    resp = web.post(
        "/requests", data="[1]", content_type="application/json", headers={"X-CSRFToken": token}
    )
    assert resp.status_code == 400


def test_json_post_needs_a_csrf_token(web: FlaskClient, people: dict[str, Any]) -> None:
    login(web, "sales1")
    resp = web.post("/requests", data=json.dumps(NEW_VMS), content_type="application/json")
    assert resp.status_code == 400
    assert db.session.query(Request).count() == 0


@pytest.mark.parametrize("who", ["sysops", "soc", "noc"])
def test_teams_cannot_create_requests(web: FlaskClient, people: dict[str, Any], who: str) -> None:
    login(web, people[who].username)
    assert web.get("/requests/new").status_code == 403
    resp = web.post("/requests", data="{}", content_type="application/json")
    assert resp.status_code in (400, 403)
    assert db.session.query(Request).count() == 0


def test_admin_can_create_requests(web: FlaskClient, people: dict[str, Any]) -> None:
    login(web, "admin1")
    assert post_json(web, "/requests", NEW_VMS).status_code == 201


def test_new_request_page_has_form_and_no_inline_script(
    web: FlaskClient, people: dict[str, Any]
) -> None:
    login(web, "sales1")
    html = web.get("/requests/new").get_data(as_text=True)
    assert 'id="request-form"' in html
    assert "js/request_form.js" in html
    assert not re.search(r"<script(?![^>]*\bsrc=)", html)  # every script is an external file
    assert re.search(r"\son(click|change|submit)=", html) is None


# ------------------------------------------------------------------ visibility


def test_sales_sees_only_their_own_requests(
    web: FlaskClient, migrated_app: Flask, people: dict[str, Any]
) -> None:
    mine = create(people["sales"])
    theirs = create(people["sales2"], {**NEW_VMS, "client_name": "Hidden Corp"})
    login(web, "sales1")
    listing = web.get("/requests").get_data(as_text=True)
    assert "Acme" in listing and "Hidden Corp" not in listing
    assert web.get(f"/requests/{mine.id}").status_code == 200
    assert web.get(f"/requests/{theirs.id}").status_code == 404
    assert web.get(f"/tickets/{theirs.tickets[0].id}").status_code == 404


def test_teams_see_only_their_own_tickets(migrated_app: Flask, people: dict[str, Any]) -> None:
    created = create(people["sales"], MODIFY)
    tickets = {t.team: t for t in created.tickets}
    for username, team in [("sysops1", Team.SYSOPS), ("soc1", Team.SOC), ("noc1", Team.NOC)]:
        client = signed_in(migrated_app, username)
        for other_team, ticket in tickets.items():
            expected = 200 if other_team is team else 404
            assert client.get(f"/tickets/{ticket.id}").status_code == expected
        queue = client.get("/queue").get_data(as_text=True)
        assert f"/tickets/{tickets[team].id}" in queue
        assert sum(f"/tickets/{t.id}" in queue for t in tickets.values()) == 1


def test_teams_cannot_open_request_pages(migrated_app: Flask, people: dict[str, Any]) -> None:
    created = create(people["sales"])
    client = signed_in(migrated_app, "sysops1")
    assert client.get("/requests").status_code == 403
    assert client.get(f"/requests/{created.id}").status_code == 403


def test_admin_sees_everything(migrated_app: Flask, people: dict[str, Any]) -> None:
    created = create(people["sales"], MODIFY)
    admin = signed_in(migrated_app, "admin1")
    assert admin.get(f"/requests/{created.id}").status_code == 200
    queue = admin.get("/queue").get_data(as_text=True)
    assert all(f"/tickets/{t.id}" in queue for t in created.tickets)
    assert all(admin.get(f"/tickets/{t.id}").status_code == 200 for t in created.tickets)


def test_sales_cannot_see_the_queue(migrated_app: Flask, people: dict[str, Any]) -> None:
    assert signed_in(migrated_app, "sales1").get("/queue").status_code == 403


# ------------------------------------------------------------------ working on tickets


def status_form(client: FlaskClient, ticket_id: int, status: str, comment: str = "") -> Response:
    return post(
        client,
        f"/tickets/{ticket_id}/status",
        {"status": status, "comment": comment},
        token_from=f"/tickets/{ticket_id}",
    )


def test_team_moves_a_ticket_through_its_lifecycle(
    migrated_app: Flask, people: dict[str, Any]
) -> None:
    ticket = create(people["sales"]).tickets[0]
    team = signed_in(migrated_app, "sysops1")
    assert status_form(team, ticket.id, "in_progress").status_code == 302
    assert reload(Ticket, ticket.id).status is TicketStatus.IN_PROGRESS
    assert status_form(team, ticket.id, "done", "VM ready: 10.0.0.9").status_code == 302
    done = reload(Ticket, ticket.id)
    assert done.status is TicketStatus.DONE
    kinds = [(e.event.value, e.actor.username) for e in done.events]
    assert kinds == [
        ("created", "sales1"),
        ("status_changed", "sysops1"),
        ("status_changed", "sysops1"),
    ]
    assert done.events[-1].comment == "VM ready: 10.0.0.9"
    assert done.events[-1].from_status is TicketStatus.IN_PROGRESS


def test_sales_sees_progress_and_the_team_comment(
    migrated_app: Flask, people: dict[str, Any]
) -> None:
    created = create(people["sales"])
    ticket = created.tickets[0]
    status_form(signed_in(migrated_app, "sysops1"), ticket.id, "in_progress", "On it")
    page = signed_in(migrated_app, "sales1").get(f"/requests/{created.id}").get_data(as_text=True)
    assert "In progress" in page and "On it" in page


def test_invalid_moves_are_refused(migrated_app: Flask, people: dict[str, Any]) -> None:
    ticket = create(people["sales"]).tickets[0]
    team = signed_in(migrated_app, "sysops1")
    status_form(team, ticket.id, "done")  # open -> done is not allowed
    status_form(team, ticket.id, "rejected", "  ")  # rejecting needs a comment
    status_form(team, ticket.id, "cancelled")  # not offered at all
    status_form(team, ticket.id, "nonsense")
    after = reload(Ticket, ticket.id)
    assert after.status is TicketStatus.OPEN
    assert len(after.events) == 1


def test_rejecting_with_a_reason(migrated_app: Flask, people: dict[str, Any]) -> None:
    ticket = create(people["sales"]).tickets[0]
    status_form(signed_in(migrated_app, "sysops1"), ticket.id, "rejected", "Not enough capacity")
    after = reload(Ticket, ticket.id)
    assert (
        after.status is TicketStatus.REJECTED and after.events[-1].comment == "Not enough capacity"
    )


def test_another_team_cannot_change_a_ticket(migrated_app: Flask, people: dict[str, Any]) -> None:
    ticket = create(people["sales"]).tickets[0]  # a Sysops ticket
    for username in ("soc1", "noc1"):
        client = signed_in(migrated_app, username)
        assert client.get(f"/tickets/{ticket.id}").status_code == 404
        assert client.post(
            f"/tickets/{ticket.id}/status", data={"status": "in_progress"}
        ).status_code in (400, 404)
    assert reload(Ticket, ticket.id).status is TicketStatus.OPEN


def test_sales_cannot_change_a_ticket(migrated_app: Flask, people: dict[str, Any]) -> None:
    ticket = create(people["sales"]).tickets[0]
    client = signed_in(migrated_app, "sales1")
    resp = client.post(f"/tickets/{ticket.id}/status", data={"status": "done"})
    assert resp.status_code in (400, 403)
    assert reload(Ticket, ticket.id).status is TicketStatus.OPEN
    page = client.get(f"/tickets/{ticket.id}").get_data(as_text=True)
    assert "Work on this ticket" not in page


def test_only_admin_can_reopen(migrated_app: Flask, people: dict[str, Any]) -> None:
    ticket = create(people["sales"]).tickets[0]
    team = signed_in(migrated_app, "sysops1")
    status_form(team, ticket.id, "rejected", "No")
    status_form(team, ticket.id, "open", "please")
    assert reload(Ticket, ticket.id).status is TicketStatus.REJECTED
    admin = signed_in(migrated_app, "admin1")
    status_form(admin, ticket.id, "open")  # needs a reason
    assert reload(Ticket, ticket.id).status is TicketStatus.REJECTED
    status_form(admin, ticket.id, "open", "Customer changed their mind")
    assert reload(Ticket, ticket.id).status is TicketStatus.OPEN


def test_assignment(migrated_app: Flask, people: dict[str, Any]) -> None:
    ticket = create(people["sales"]).tickets[0]
    team = signed_in(migrated_app, "sysops1")

    def assign(client: FlaskClient, who: str) -> Response:
        return post(
            client,
            f"/tickets/{ticket.id}/assign",
            {"assignee": who},
            token_from=f"/tickets/{ticket.id}",
        )

    assign(team, str(people["sysops2"].id))
    assert reload(Ticket, ticket.id).assignee.username == "sysops2"
    assert reload(Ticket, ticket.id).events[-1].event.value == "assigned"
    assign(team, str(people["soc"].id))  # not a member of the Sysops team
    assert reload(Ticket, ticket.id).assignee.username == "sysops2"
    assign(team, "")
    assert reload(Ticket, ticket.id).assignee is None

    mine = signed_in(migrated_app, "sysops2")
    assign(mine, str(people["sysops2"].id))
    queue = mine.get("/queue?mine=1").get_data(as_text=True)
    assert f"/tickets/{ticket.id}" in queue
    assert f"/tickets/{ticket.id}" not in team.get("/queue?mine=1").get_data(as_text=True)


def test_deactivated_users_cannot_be_assigned(migrated_app: Flask, people: dict[str, Any]) -> None:
    ticket = create(people["sales"]).tickets[0]
    people["sysops2"].is_active = False
    db.session.commit()
    team = signed_in(migrated_app, "sysops1")
    post(
        team,
        f"/tickets/{ticket.id}/assign",
        {"assignee": str(people["sysops2"].id)},
        token_from=f"/tickets/{ticket.id}",
    )
    assert reload(Ticket, ticket.id).assignee is None


def test_comments_by_sales_and_team(migrated_app: Flask, people: dict[str, Any]) -> None:
    ticket = create(people["sales"]).tickets[0]
    for username, text in [("sales1", "Customer needs it Friday"), ("sysops1", "Noted")]:
        client = signed_in(migrated_app, username)
        post(
            client,
            f"/tickets/{ticket.id}/comment",
            {"text": text},
            token_from=f"/tickets/{ticket.id}",
        )
    events = [
        (e.actor.username, e.comment)
        for e in reload(Ticket, ticket.id).events
        if e.event.value == "commented"
    ]
    assert events == [("sales1", "Customer needs it Friday"), ("sysops1", "Noted")]
    # status did not change
    assert reload(Ticket, ticket.id).status is TicketStatus.OPEN


def test_other_sales_cannot_comment(migrated_app: Flask, people: dict[str, Any]) -> None:
    ticket = create(people["sales"]).tickets[0]
    client = signed_in(migrated_app, "sales2")
    resp = client.post(f"/tickets/{ticket.id}/comment", data={"text": "hi"})
    assert resp.status_code in (400, 404)
    assert all(e.event.value != "commented" for e in reload(Ticket, ticket.id).events)


def test_empty_comment_is_refused(migrated_app: Flask, people: dict[str, Any]) -> None:
    ticket = create(people["sales"]).tickets[0]
    post(
        signed_in(migrated_app, "sales1"),
        f"/tickets/{ticket.id}/comment",
        {"text": "   "},
        token_from=f"/tickets/{ticket.id}",
    )
    assert len(reload(Ticket, ticket.id).events) == 1


def test_html_in_user_text_is_escaped(migrated_app: Flask, people: dict[str, Any]) -> None:
    payload = {
        **NEW_VMS,
        "client_name": "<script>alert(1)</script>",
        "notes": "<img src=x onerror=alert(1)>",
    }
    created = create(people["sales"], payload)
    page = signed_in(migrated_app, "sales1").get(f"/requests/{created.id}").get_data(as_text=True)
    assert "<script>alert(1)</script>" not in page and "<img src=x" not in page
    assert "&lt;script&gt;" in page


# ------------------------------------------------------------------ cancelling


def test_sales_cancels_an_untouched_request(migrated_app: Flask, people: dict[str, Any]) -> None:
    created = create(people["sales"], MODIFY)
    client = signed_in(migrated_app, "sales1")
    post(
        client,
        f"/requests/{created.id}/cancel",
        {"comment": "Customer withdrew"},
        token_from=f"/requests/{created.id}",
    )
    after = reload(Request, created.id)
    assert after.cancelled_at is not None
    assert {t.status for t in after.tickets} == {TicketStatus.CANCELLED}
    assert all(t.events[-1].event.value == "cancelled" for t in after.tickets)
    page = client.get(f"/requests/{created.id}").get_data(as_text=True)
    assert "Cancelled" in page and "Cancel this request" not in page
    # cancelled tickets leave the active queue
    team = signed_in(migrated_app, "sysops1")
    assert f"/tickets/{after.tickets[0].id}" not in team.get("/queue").get_data(as_text=True)


def test_cannot_cancel_once_a_team_started(migrated_app: Flask, people: dict[str, Any]) -> None:
    created = create(people["sales"], MODIFY)
    sysops_ticket = next(t for t in created.tickets if t.team is Team.SYSOPS)
    status_form(signed_in(migrated_app, "sysops1"), sysops_ticket.id, "in_progress")
    client = signed_in(migrated_app, "sales1")
    page = client.get(f"/requests/{created.id}").get_data(as_text=True)
    assert "Cancel this request" not in page
    client.post(
        f"/requests/{created.id}/cancel",
        data={"csrf_token": csrf_meta(client, f"/requests/{created.id}")},
    )
    assert reload(Request, created.id).cancelled_at is None


def test_other_sales_cannot_cancel(migrated_app: Flask, people: dict[str, Any]) -> None:
    created = create(people["sales"])
    client = signed_in(migrated_app, "sales2")
    client.post(
        f"/requests/{created.id}/cancel", data={"csrf_token": csrf_meta(client, "/requests/new")}
    )
    assert reload(Request, created.id).cancelled_at is None


# ------------------------------------------------------------------ queue


def test_queue_filters_and_pagination(migrated_app: Flask, people: dict[str, Any]) -> None:
    for i in range(27):
        create(people["sales"], {**NEW_VMS, "client_name": f"Client {i:02d}"})
    done = create(people["sales"], {**NEW_VMS, "client_name": "Finished 100%"})
    done.tickets[0].status = TicketStatus.DONE
    db.session.commit()

    team = signed_in(migrated_app, "sysops1")
    first = team.get("/queue").get_data(as_text=True)
    assert first.count('href="/tickets/') == 25
    assert "Page 1 of 2" in first
    assert team.get("/queue?page=2").get_data(as_text=True).count('href="/tickets/') == 2
    assert team.get("/queue?page=999").status_code == 200  # out of range is empty, not an error
    assert team.get("/queue?page=abc").status_code == 200

    assert "Finished" not in first  # finished tickets are hidden by default
    assert "Finished" in team.get("/queue?all=1&q=finished").get_data(as_text=True)
    assert "Finished" in team.get("/queue?status=done").get_data(as_text=True)
    only = team.get("/queue?q=client 07").get_data(as_text=True)
    assert only.count('href="/tickets/') == 1 and "Client 07" in only
    assert "Finished" in team.get("/queue?q=100%25&all=1").get_data(as_text=True)  # % is literal
    assert team.get("/queue?q=%25&all=1").get_data(as_text=True).count('href="/tickets/') == 1
    assert team.get("/queue?status=bogus").status_code == 200


def test_admin_queue_can_filter_by_team(migrated_app: Flask, people: dict[str, Any]) -> None:
    created = create(people["sales"], MODIFY)
    admin = signed_in(migrated_app, "admin1")
    soc_ticket = next(t for t in created.tickets if t.team is Team.SOC)
    only_soc = admin.get("/queue?team=soc").get_data(as_text=True)
    assert only_soc.count('href="/tickets/') == 1 and f"/tickets/{soc_ticket.id}" in only_soc


def test_a_teams_team_filter_cannot_widen_its_view(
    migrated_app: Flask, people: dict[str, Any]
) -> None:
    created = create(people["sales"], MODIFY)
    soc = signed_in(migrated_app, "soc1")
    page = soc.get("/queue?team=sysops").get_data(as_text=True)
    assert page.count('href="/tickets/') == 1
    assert all(f"/tickets/{t.id}" not in page for t in created.tickets if t.team is not Team.SOC)


def test_home_page_shows_counts(migrated_app: Flask, people: dict[str, Any]) -> None:
    create(people["sales"], MODIFY)
    home = signed_in(migrated_app, "sysops1").get("/").get_data(as_text=True)
    assert "Open: 1" in home
    assert "Open: 3" in signed_in(migrated_app, "admin1").get("/").get_data(as_text=True)


def test_ticket_event_history_survives_in_order(
    migrated_app: Flask, people: dict[str, Any]
) -> None:
    ticket = create(people["sales"]).tickets[0]
    team = signed_in(migrated_app, "sysops1")
    status_form(team, ticket.id, "in_progress")
    post(
        team,
        f"/tickets/{ticket.id}/comment",
        {"text": "working"},
        token_from=f"/tickets/{ticket.id}",
    )
    events = reload(Ticket, ticket.id).events
    assert [e.event.value for e in events] == ["created", "status_changed", "commented"]
    assert db.session.query(TicketEvent).count() == 3
