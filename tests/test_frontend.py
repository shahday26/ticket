"""Structure checks on every rendered page: accessibility basics and CSP-safe markup.

These are cheap guards that run with the rest of the tests. They do not replace looking at the
pages (or an axe run in a real browser), but they catch the regressions that are easy to introduce:
a field without a label, a skipped heading level, an inline style that the CSP would block, a table
without headers.
"""

from html.parser import HTMLParser
from typing import Any

import pytest
from flask.testing import FlaskClient

from app.models import Request, Role
from tests.helpers import login, make_user
from tests.test_portal import MODIFY, create

pytestmark = pytest.mark.db

VOID = {"input", "meta", "link", "br", "hr", "img"}
UNLABELLED_OK = {"hidden", "submit", "button", "reset"}


class Page(HTMLParser):
    """Collects what the checks need from one HTML document."""

    def __init__(self) -> None:
        super().__init__()
        self.lang: str | None = None
        self.title = ""
        self.in_title = False
        self.meta: dict[str, str] = {}
        self.headings: list[int] = []
        self.ids: list[str] = []
        self.hrefs: list[str] = []
        self.first_link: str | None = None
        self.controls: list[dict[str, Any]] = []  # fields, each with whether a label covers it
        self.label_for: set[str] = set()
        self.label_depth = 0
        self.buttons_without_type: list[str] = []
        self.inline_problems: list[str] = []
        self.current: list[str] = []  # aria-current items
        self.tables = 0
        self.tables_with_caption = 0
        self.th_without_scope = 0
        self.scroll_regions_ok = True
        self._wrap_stack: list[bool] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: (v or "") for k, v in attrs}
        if tag == "html":
            self.lang = a.get("lang")
        elif tag == "title":
            self.in_title = True
        elif tag == "meta" and "name" in a:
            self.meta[a["name"]] = a.get("content", "")
        elif tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            self.headings.append(int(tag[1]))
        elif tag == "a":
            href = a.get("href", "")
            self.hrefs.append(href)
            if self.first_link is None:
                self.first_link = href
        elif tag == "label":
            self.label_depth += 1
            if "for" in a:
                self.label_for.add(a["for"])
        elif tag in {"input", "select", "textarea"}:
            kind = a.get("type", "text") if tag == "input" else tag
            if kind not in UNLABELLED_OK:
                self.controls.append(
                    {
                        "desc": f"<{tag} name={a.get('name') or a.get('data-f')!r} type={kind}>",
                        "id": a.get("id"),
                        "wrapped": self.label_depth > 0,
                        "aria": bool(a.get("aria-label") or a.get("aria-labelledby")),
                    }
                )
        elif tag == "button" and "type" not in a:
            self.buttons_without_type.append(a.get("class", "") or "?")
        elif tag == "table":
            self.tables += 1
        elif tag == "caption":
            self.tables_with_caption += 1
        elif tag == "th" and "scope" not in a:
            self.th_without_scope += 1
        elif tag == "script" and "src" not in a:
            self.inline_problems.append("inline <script>")
        if "id" in a:
            self.ids.append(a["id"])
        if "aria-current" in a:
            self.current.append(a["aria-current"])
        for name in a:
            if name == "style" or name.startswith("on"):
                self.inline_problems.append(f"{name}= on <{tag}>")
        if a.get("class", "") and "table-wrap" in a["class"].split():
            reachable = a.get("tabindex") == "0" and a.get("role") == "region"
            self.scroll_regions_ok &= reachable and bool(a.get("aria-label"))

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self.in_title = False
        elif tag == "label":
            self.label_depth -= 1

    def handle_data(self, data: str) -> None:
        if self.in_title:
            self.title += data

    def unlabelled(self) -> list[str]:
        return [
            c["desc"]
            for c in self.controls
            if not (c["wrapped"] or c["aria"] or (c["id"] and c["id"] in self.label_for))
        ]


def parse(html: str) -> Page:
    page = Page()
    page.feed(html)
    return page


@pytest.fixture
def pages(web: FlaskClient) -> dict[str, tuple[str, str]]:
    """(role, path) for every kind of page, with data behind the detail pages."""
    sales = make_user("sales1", Role.SALES)
    make_user("sysops1", Role.SYSOPS)
    make_user("admin1", Role.ADMIN)
    new_vms: Request = create(sales)
    modify: Request = create(sales, MODIFY)
    ticket_id = new_vms.tickets[0].id
    return {
        "login": ("", "/login"),
        "sales home": ("sales1", "/"),
        "sales requests": ("sales1", "/requests"),
        "sales new request": ("sales1", "/requests/new"),
        "sales request": ("sales1", f"/requests/{modify.id}"),
        "sysops queue": ("sysops1", "/queue"),
        "sysops ticket": ("sysops1", f"/tickets/{ticket_id}"),
        "admin users": ("admin1", "/admin/users"),
        "admin new user": ("admin1", "/admin/users/new"),
        "change password": ("sales1", "/account/password"),
        "not found": ("sales1", "/no-such-page"),
    }


def render_all(web: FlaskClient, pages: dict[str, tuple[str, str]]) -> dict[str, Page]:
    result: dict[str, Page] = {}
    by_user: dict[str, list[tuple[str, str]]] = {}
    for name, (user, path) in pages.items():
        by_user.setdefault(user, []).append((name, path))
    for user, items in by_user.items():
        client = web.application.test_client()
        if user:
            login(client, user)
        for name, path in items:
            result[name] = parse(client.get(path).get_data(as_text=True))
    return result


def test_every_page_has_the_basics(web: FlaskClient, pages: dict[str, tuple[str, str]]) -> None:
    for name, page in render_all(web, pages).items():
        assert page.lang == "en", name
        assert page.title.strip(), name
        assert "width=device-width" in page.meta.get("viewport", ""), name
        assert page.meta.get("color-scheme") == "light dark", name
        assert page.headings.count(1) == 1, f"{name}: needs exactly one h1, has {page.headings}"
        duplicates = sorted({i for i in page.ids if page.ids.count(i) > 1})
        assert duplicates == [], f"{name}: duplicate ids {duplicates}"


def test_heading_levels_do_not_skip(web: FlaskClient, pages: dict[str, tuple[str, str]]) -> None:
    for name, page in render_all(web, pages).items():
        for before, after in zip(page.headings, page.headings[1:], strict=False):
            assert after <= before + 1, f"{name}: h{before} is followed by h{after}"


def test_skip_link_is_first_and_has_a_target(
    web: FlaskClient, pages: dict[str, tuple[str, str]]
) -> None:
    for name, page in render_all(web, pages).items():
        assert page.first_link == "#main", name
        assert "main" in page.ids, name


def test_every_field_has_a_label(web: FlaskClient, pages: dict[str, tuple[str, str]]) -> None:
    for name, page in render_all(web, pages).items():
        assert page.unlabelled() == [], name


def test_new_request_templates_are_labelled_too(
    web: FlaskClient, pages: dict[str, tuple[str, str]]
) -> None:
    """The JS clones the <template> blocks, so they count though the browser keeps them inert."""
    page = render_all(web, {"new": pages["sales new request"]})["new"]
    assert len(page.controls) > 20  # the form really was parsed, templates included
    assert page.unlabelled() == []


def test_tables_have_captions_headers_and_a_keyboard_reachable_scroll_region(
    web: FlaskClient, pages: dict[str, tuple[str, str]]
) -> None:
    seen = 0
    for name, page in render_all(web, pages).items():
        assert page.tables == page.tables_with_caption, f"{name}: table without caption"
        assert page.th_without_scope == 0, f"{name}: th without scope"
        assert page.scroll_regions_ok, f"{name}: scroll wrapper needs role, label and tabindex=0"
        seen += page.tables
    assert seen >= 3  # requests, queue and users all have one


def test_markup_is_csp_safe_and_buttons_have_types(
    web: FlaskClient, pages: dict[str, tuple[str, str]]
) -> None:
    for name, page in render_all(web, pages).items():
        assert page.inline_problems == [], name
        assert page.buttons_without_type == [], name


@pytest.mark.parametrize(
    ("user", "path", "current"),
    [
        ("sales1", "/", "Home"),
        ("sales1", "/requests", "Requests"),
        ("sales1", "/requests/new", "New request"),
        ("sysops1", "/queue", "Queue"),
        ("admin1", "/admin/users", "Users"),
    ],
)
def test_navigation_marks_the_current_page(
    web: FlaskClient, pages: dict[str, tuple[str, str]], user: str, path: str, current: str
) -> None:
    client = web.application.test_client()
    login(client, user)
    html = client.get(path).get_data(as_text=True)
    assert f'aria-current="page">{current}</a>' in html
    assert html.count("aria-current") == 1
