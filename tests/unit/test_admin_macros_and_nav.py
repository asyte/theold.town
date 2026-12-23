"""The admin panel shell without a database: the navigation registry
(app/admin/nav.py) and the shared macros (app/templates/admin/macros.html)."""

import gettext
import re
from html.parser import HTMLParser
from types import SimpleNamespace
from typing import Any

import pytest

from app.admin.nav import ADMIN_ONLY, ORDER, Navigation, NavItem, nav_items, navigation
from app.models.user import UserRole
from app.templating import query_url, templates

# Navigation


def fake_request(path: str, role: UserRole | None) -> Any:
    """Just what `nav_items` reads from a request."""
    state = SimpleNamespace(
        user=object() if role else None,
        user_role=role,
        translations=gettext.NullTranslations(),
    )
    return SimpleNamespace(state=state, url=SimpleNamespace(path=path))


@pytest.fixture(autouse=True)
def null_translations(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.admin.nav.gettext", lambda request: lambda text: text)


def test_items_are_shown_in_the_panel_order_whatever_the_registration_order() -> None:
    registry = Navigation()
    registry.register(NavItem("account", "Account", "/account"))
    registry.register(NavItem("photos", "Photos", "/photos"))
    registry.register(NavItem("dashboard", "Dashboard", "/"))
    assert [item.key for item in registry.items()] == ["dashboard", "photos", "account"]


def test_navigation_renders_only_registered_items() -> None:
    registry = Navigation()
    registry.register(NavItem("dashboard", "Dashboard", "/"))
    registry.register(NavItem("flags", "Flags", "/flags"))
    shown = nav_items(fake_request("/", UserRole.ADMIN), registry)
    assert [(item.label, item.path) for item in shown] == [("Dashboard", "/"), ("Flags", "/flags")]


def test_the_app_registers_the_features_that_exist() -> None:
    import app.main  # noqa: F401  (imports every admin router)

    assert [item.key for item in navigation.items()] == [
        "dashboard",
        "municipalities",
        "photos",
        "activity",
        "account",
    ]


def test_admin_only_items_are_hidden_from_representatives() -> None:
    registry = Navigation()
    registry.register(NavItem("dashboard", "Dashboard", "/"))
    registry.register(NavItem("activity", "Activity log", "/activity", roles=ADMIN_ONLY))
    admin = nav_items(fake_request("/", UserRole.ADMIN), registry)
    representative = nav_items(fake_request("/", UserRole.REPRESENTATIVE), registry)
    assert [item.label for item in admin] == ["Dashboard", "Activity log"]
    assert [item.label for item in representative] == ["Dashboard"]


def test_nothing_is_shown_without_a_signed_in_user() -> None:
    registry = Navigation()
    registry.register(NavItem("dashboard", "Dashboard", "/"))
    assert nav_items(fake_request("/", None), registry) == []


@pytest.mark.parametrize(
    ("path", "current"),
    [
        ("/", ["Dashboard"]),
        ("/activity", ["Activity log"]),
        ("/activity/1234", ["Activity log"]),
        ("/activityish", []),
        ("/account", []),
    ],
)
def test_the_current_page_is_marked(path: str, current: list[str]) -> None:
    registry = Navigation()
    registry.register(NavItem("dashboard", "Dashboard", "/"))
    registry.register(NavItem("activity", "Activity log", "/activity"))
    shown = nav_items(fake_request(path, UserRole.ADMIN), registry)
    assert [item.label for item in shown if item.current] == current


def test_unknown_and_duplicate_keys_are_refused() -> None:
    registry = Navigation()
    with pytest.raises(ValueError, match="unknown navigation item"):
        registry.register(NavItem("albums", "Albums", "/albums"))
    registry.register(NavItem("photos", "Photos", "/photos"))
    registry.register(NavItem("photos", "Photos", "/photos"))  # the same again is fine
    with pytest.raises(ValueError, match="already registered"):
        registry.register(NavItem("photos", "Pictures", "/pictures"))


def test_the_order_lists_the_panel_sections() -> None:
    assert ORDER == (
        "dashboard",
        "municipalities",
        "photos",
        "flags",
        "policies",
        "activity",
        "account",
    )


# Macros


class Tags(HTMLParser):
    """Start tags with their attributes, and the text of the page."""

    def __init__(self, html: str) -> None:
        super().__init__()
        self.tags: list[tuple[str, dict[str, str | None]]] = []
        self.text: list[str] = []
        self.feed(html)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.append((tag, dict(attrs)))

    def handle_data(self, data: str) -> None:
        if data.strip():
            self.text.append(data.strip())

    def all(self, tag: str) -> list[dict[str, str | None]]:
        return [attrs for name, attrs in self.tags if name == tag]

    def by_id(self, element_id: str) -> tuple[str, dict[str, str | None]]:
        [found] = [(name, attrs) for name, attrs in self.tags if attrs.get("id") == element_id]
        return found


def render(call: str, **context: Any) -> str:
    source = (
        '{% from "admin/macros.html" import input, textarea, select, error_summary, button,'
        " sort_header, pagination with context %}" + call
    )
    template = templates.env.from_string(source)
    return template.render(translations=gettext.NullTranslations(), **context)


def test_a_field_ties_its_label_hint_and_errors_to_the_control() -> None:
    html = render(
        '{{ input("new_password", "New password", type="password", errors=errors,'
        ' hint="At least 12 characters.", attrs={"required": true, "minlength": 12}) }}',
        errors={"new_password": ["Too short.", "Too common."]},
    )
    page = Tags(html)
    [label] = page.all("label")
    [control] = page.all("input")
    assert label["for"] == control["id"] == "new-password"
    assert control["name"] == "new_password"
    assert control["aria-describedby"] == "new-password-hint new-password-error"
    assert control["aria-invalid"] == "true"
    assert page.by_id("new-password-hint")[0] == "p"
    assert page.by_id("new-password-error")[0] == "ul"
    assert "Too short." in page.text and "Too common." in page.text
    assert control["required"] is None and control["minlength"] == "12"
    assert "value" not in control  # a password is never written back


def test_a_field_without_errors_is_not_marked_invalid() -> None:
    html = render(
        '{{ input("email", "Email", value="a@example.org", hint="Sign-in address.",'
        ' errors={"name": ["Enter your name."]}) }}'
    )
    [control] = Tags(html).all("input")
    assert control["aria-describedby"] == "email-hint"
    assert "aria-invalid" not in control
    assert control["value"] == "a@example.org"
    assert "Enter your name." not in html  # another field's problem


def test_a_field_without_hint_or_errors_has_no_description() -> None:
    [control] = Tags(render('{{ input("name", "Name") }}')).all("input")
    assert "aria-describedby" not in control and "aria-invalid" not in control


def test_one_message_as_a_string_works_like_a_list() -> None:
    html = render('{{ input("to", "To", errors=errors, prefix="filter-") }}', errors={"to": "Bad."})
    page = Tags(html)
    [control] = page.all("input")
    assert control["id"] == "filter-to"
    assert control["aria-describedby"] == "filter-to-error"
    assert "Bad." in page.text


def test_values_and_messages_are_escaped() -> None:
    html = render(
        '{{ input("name", "Name", value=value, errors={"name": [value]}) }}',
        value='"><script>alert(1)</script>',
    )
    assert "<script>" not in html
    [control] = Tags(html).all("input")
    assert control["value"] == '"><script>alert(1)</script>'


def test_select_and_textarea_use_the_same_ties() -> None:
    html = render(
        '{{ select("action", "Action", [("", "All"), ("published", "Published")],'
        ' value="published", errors={"action": "Choose one."}) }}'
        '{{ textarea("note", "Note", value="Hi", hint="Short.") }}'
    )
    page = Tags(html)
    [select] = page.all("select")
    assert select["aria-describedby"] == "action-error" and select["aria-invalid"] == "true"
    assert [option.get("selected", "no") for option in page.all("option")] == ["no", None]
    [area] = page.all("textarea")
    assert area["id"] == "note" and area["aria-describedby"] == "note-hint"


def test_the_error_summary_links_each_problem_to_its_field() -> None:
    html = render(
        "{{ error_summary(errors, ids={'name': 'profile-name'}) }}",
        errors={"name": ["Enter your name."], "new_password": "Too short."},
    )
    page = Tags(html)
    [summary] = [attrs for _, attrs in page.tags if attrs.get("class") == "error-summary"]
    assert summary["role"] == "alert" and summary["tabindex"] == "-1"
    assert [link["href"] for link in page.all("a")] == ["#profile-name", "#new-password"]
    assert "There is a problem" in page.text


def test_no_summary_without_errors() -> None:
    assert render("{{ error_summary({}) }}").strip() == ""


def test_buttons() -> None:
    page = Tags(
        render('{{ button("Save") }}{{ button("Delete", kind="danger", name="go", value="1") }}')
    )
    save, delete = page.all("button")
    assert (save["class"], save["type"]) == ("button", "submit")
    assert delete["class"] == "button button--danger"
    assert (delete["name"], delete["value"]) == ("go", "1")


def test_sort_header_marks_the_sorted_column_and_links_the_other_way() -> None:
    html = render(
        '{{ sort_header("Title", "title", "title", "asc", query={"q": "mill"}) }}'
        '{{ sort_header("Date", "date", "title", "asc", query={"q": "mill"}) }}'
    )
    page = Tags(html)
    title, date = page.all("th")
    assert title["aria-sort"] == "ascending" and "aria-sort" not in date
    title_link, date_link = page.all("a")
    assert title_link["href"] == "?q=mill&sort=title&dir=desc"
    assert date_link["href"] == "?q=mill&sort=date&dir=asc"
    assert ", sort descending" in page.text and ", sort ascending" in page.text


def test_pagination_keeps_the_query_and_names_the_pages() -> None:
    html = render(
        '{{ pagination(2, 3, query={"entity": "photo", "page": 9}, next_label="Older") }}'
    )
    page = Tags(html)
    [nav] = page.all("nav")
    assert nav["aria-label"] == "Pages"
    previous, following = page.all("a")
    assert (previous["href"], previous["rel"]) == ("?entity=photo&page=1", "prev")
    assert (following["href"], following["rel"]) == ("?entity=photo&page=3", "next")
    assert "Page 2 of 3" in page.text and "Previous" in page.text and "Older" in page.text


def test_no_pagination_for_one_page() -> None:
    assert render("{{ pagination(1, 1) }}").strip() == ""


def test_query_url_drops_empty_values() -> None:
    assert query_url({"a": "", "b": "x", "c": None}, page=2) == "?b=x&page=2"
    assert query_url() == "?"
    assert re.fullmatch(r"\?q=a\+b%26c", query_url({"q": "a b&c"}))


def test_query_url_keeps_multiple_selections() -> None:
    query = {"status": ["draft", "published"]}
    assert query_url(query, page=2) == "?status=draft&status=published&page=2"
