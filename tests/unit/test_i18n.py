"""Interface translation (app/i18n/): catalogs, language choice, the switcher, the
completeness check and extraction."""

import re
from html.parser import HTMLParser
from pathlib import Path

import pytest
from babel.messages.catalog import Catalog
from babel.messages.pofile import write_po
from fastapi.testclient import TestClient

from app.i18n import Catalogs
from app.i18n.__main__ import main as i18n_main
from app.i18n.catalogs import LanguageConfigError, completeness
from app.i18n.extract import TEMPLATE_PATH, extract_messages, render_template, update_template
from app.i18n.negotiation import match_language, parse_accept_language, select_language
from app.i18n.web import safe_next
from app.main import create_app

APEX = "theold.town"
TOWN = "pontiac.theold.town"
ADMIN = "admin.theold.town"
PSEUDO = "en-XA"

_ACCENTS = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "åƀçđéƒĝĥîĵķļɱñöþǫŕšţûṽŵẋýžÅƁÇĐÉƑĜĤÎĴĶĻṀÑÖÞǪŔŠŢÛṼŴẊÝŽ",
)
_PLACEHOLDER = re.compile(r"(%\([a-z_]+\)[sd])")


def pseudo(text: str) -> str:
    """A pseudo-translation: accented letters in brackets, placeholders kept."""
    parts = _PLACEHOLDER.split(text)
    return (
        "⟦"
        + "".join(p if _PLACEHOLDER.fullmatch(p) else p.translate(_ACCENTS) for p in parts)
        + "⟧"
    )


def write_catalogs(
    directory: Path,
    languages: dict[str, bool],
    translations: dict[str, dict[str, str | tuple[str, str]]] | None = None,
    fuzzy: dict[str, set[str]] | None = None,
) -> Catalogs:
    """A catalog folder: `languages` maps tags to `complete`; English is added.
    Every language not in `translations` is pseudo-translated in full; `fuzzy`
    marks strings fuzzy. The template is the app's real strings."""
    directory.mkdir(parents=True, exist_ok=True)
    lines = ['[en]\nname = "English"\ncomplete = true\n']
    for code, complete in languages.items():
        lines.append(f'[{code}]\nname = "Name of {code}"\ncomplete = {str(complete).lower()}\n')
    (directory / "languages.toml").write_text("\n".join(lines), encoding="utf-8")
    template = extract_messages()
    (directory / "messages.pot").write_bytes(render_template(template))

    for code in languages:
        catalog = Catalog(domain="messages")
        given = (translations or {}).get(code)
        for message in template:
            if not message.id:
                continue
            plural = not isinstance(message.id, str)
            text = message.id[0] if plural else message.id
            string: str | tuple[str, ...]
            if given is None:
                string = tuple(pseudo(form) for form in message.id) if plural else pseudo(text)
            else:
                string = given.get(text, "")
                if plural and isinstance(string, str):
                    string = (string, string)  # the same text for every plural form
            catalog.add(
                message.id,
                string,
                context=message.context,
                flags=["fuzzy"] if text in (fuzzy or {}).get(code, set()) else [],
            )
        folder = directory / code.replace("-", "_") / "LC_MESSAGES"
        folder.mkdir(parents=True)
        with (folder / "messages.po").open("wb") as file:
            write_po(file, catalog)
    return Catalogs(directory)


@pytest.fixture
def pseudo_catalogs(tmp_path: Path) -> Catalogs:
    return write_catalogs(tmp_path / "i18n", {PSEUDO: True})


@pytest.fixture
def client(pseudo_catalogs: Catalogs) -> TestClient:
    return TestClient(create_app(catalogs=pseudo_catalogs), follow_redirects=False)


class Text(HTMLParser):
    """Text a visitor sees or hears: text nodes and labelling attributes."""

    LABELS = ("title", "aria-label", "alt", "placeholder")

    def __init__(self, html: str) -> None:
        super().__init__()
        self.texts: list[str] = []
        self.lang = ""
        self.feed(html)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "html":
            self.lang = dict(attrs).get("lang") or ""
        self.texts.extend(value for name, value in attrs if name in self.LABELS and value)

    def handle_data(self, data: str) -> None:
        if data.strip():
            self.texts.append(data.strip())


# --- A template string renders in a test locale -------------------------------------


def test_page_renders_in_the_pseudo_locale(client: TestClient) -> None:
    response = client.get("/", headers={"Host": APEX, "Cookie": f"lang={PSEUDO}"})
    page = Text(response.text)
    assert page.lang == PSEUDO
    assert pseudo("Skip to main content") in page.texts
    assert pseudo("Home") in page.texts
    assert "Skip to main content" not in response.text


def test_error_page_strings_from_python_are_translated(client: TestClient) -> None:
    response = client.get("/nope", headers={"Host": TOWN, "Cookie": f"lang={PSEUDO}"})
    assert response.status_code == 404
    assert f"<h1>{pseudo('Page not found')}</h1>" in response.text
    # A placeholder is filled in after translation.
    assert pseudo("Error %(code)s").replace("%(code)s", "404") in response.text


PAGES = [(APEX, "/"), (TOWN, "/"), (ADMIN, "/"), (APEX, "/nope"), (ADMIN, "/nope")]
# Not translated: the site's name, a municipality's name, language names.
UNTRANSLATED = {"The Old Town", "pontiac", "English", f"Name of {PSEUDO}"}


@pytest.mark.parametrize(("host", "path"), PAGES)
def test_every_visible_string_is_marked_for_translation(
    client: TestClient, host: str, path: str
) -> None:
    """In the pseudo-locale every string a visitor meets is bracketed; plain English
    text means a string that is not wrapped (or not yet extracted)."""
    page = Text(client.get(path, headers={"Host": host, "Cookie": f"lang={PSEUDO}"}).text)
    # Page titles join a page's name and the site's name with a dash.
    pieces = [piece for text in page.texts for piece in text.split(" \u2013 ")]
    unwrapped = [
        text
        for text in pieces
        if "⟦" not in text and text not in UNTRANSLATED and re.search("[A-Za-z]", text)
    ]
    assert unwrapped == []


def test_template_is_up_to_date() -> None:
    """`python -m app.i18n extract` has been run since the strings last changed."""
    assert update_template(check=True) is False, "run `python -m app.i18n extract`"


# --- Locale selection order ---------------------------------------------------------

ALLOWED = ["en", "fr", "pt-BR"]


@pytest.mark.parametrize(
    ("cookie", "accept", "expected"),
    [
        ("fr", "pt-BR", "fr"),  # the cookie wins
        ("FR", None, "fr"),  # compared without case
        ("de", "pt-BR,fr;q=0.5", "pt-BR"),  # unsupported cookie: Accept-Language
        (None, "de, fr;q=0.8, en;q=0.9", "en"),  # by weight, not order
        (None, "fr-CA", "fr"),  # a regional variant finds the language
        (None, "pt", "pt-BR"),  # and the language finds its regional form
        (None, "de, es", "en"),  # nothing matches: the default
        (None, "fr;q=0, de", "en"),  # q=0 means not wanted
        (None, None, "en"),
        ("", "", "en"),
    ],
)
def test_select_language(cookie: str | None, accept: str | None, expected: str) -> None:
    assert select_language(cookie, accept, ALLOWED, "en") == expected


def test_parse_accept_language() -> None:
    header = "fr-CA, fr;q=0.9, *;q=0.5, en;q=0.9, bad tag, de;q=x, es;q=0"
    assert parse_accept_language(header) == ["fr-CA", "fr", "en"]


def test_match_language_shortens_the_tag() -> None:
    assert match_language("zh-Hant-TW", ["en", "zh-Hant"]) == "zh-Hant"
    assert match_language("de", ["en"]) is None


def test_selection_order_on_a_page(client: TestClient) -> None:
    def lang(headers: dict[str, str]) -> str:
        return Text(client.get("/", headers={"Host": APEX, **headers}).text).lang

    assert lang({}) == "en"
    assert lang({"Accept-Language": f"{PSEUDO}, en;q=0.5"}) == PSEUDO
    assert lang({"Accept-Language": PSEUDO, "Cookie": "lang=en"}) == "en"
    assert lang({"Accept-Language": PSEUDO, "Cookie": "lang=xx"}) == PSEUDO


def test_only_complete_languages_are_offered(tmp_path: Path) -> None:
    catalogs = write_catalogs(tmp_path, {"fr": False})
    client = TestClient(create_app(catalogs=catalogs))
    response = client.get("/", headers={"Host": APEX, "Cookie": "lang=fr"})
    assert Text(response.text).lang == "en"
    assert "language-switcher" not in response.text


def test_html_responses_vary_by_language(client: TestClient) -> None:
    response = client.get("/", headers={"Host": APEX})
    assert {"Accept-Language", "Cookie"} <= {v.strip() for v in response.headers["vary"].split(",")}
    assert "vary" not in client.get("/static/css/base.css", headers={"Host": APEX}).headers


# --- Language switcher --------------------------------------------------------------


def test_switcher_is_hidden_with_one_language() -> None:
    response = TestClient(create_app()).get("/", headers={"Host": APEX})
    assert "language-switcher" not in response.text


@pytest.mark.parametrize(("host", "path"), [(APEX, "/"), (TOWN, "/"), (ADMIN, "/sign-in")])
def test_switcher_lists_languages_and_marks_the_current_one(
    client: TestClient, host: str, path: str
) -> None:
    html = client.get(f"{path}?a=1", headers={"Host": host, "Cookie": f"lang={PSEUDO}"}).text
    assert '<form class="language-switcher" method="post" action="/language">' in html
    assert '<option value="en" lang="en">English</option>' in html
    assert f'<option value="{PSEUDO}" lang="{PSEUDO}" selected>' in html
    assert f'<input type="hidden" name="next" value="{path}?a=1">' in html
    assert '<label for="language-switcher-lang">' in html


def test_switcher_on_the_admin_host_needs_the_csrf_token(pseudo_catalogs: Catalogs) -> None:
    app = create_app(catalogs=pseudo_catalogs)
    with TestClient(app, base_url=f"https://{ADMIN}", follow_redirects=False) as admin:
        page = admin.get("/sign-in")
        found = re.search(r'<input type="hidden" name="csrf_token" value="([^"]+)">', page.text)
        assert found is not None
        assert page.headers["set-cookie"].startswith("__Host-csrf=")
        assert admin.post("/language", data={"lang": PSEUDO}).status_code == 403
        response = admin.post(
            "/language", data={"lang": PSEUDO, "next": "/", "csrf_token": found.group(1)}
        )
    assert response.status_code == 303
    assert response.headers["set-cookie"].startswith(f"lang={PSEUDO};")


@pytest.mark.parametrize("host", [APEX, TOWN])
def test_switcher_on_public_hosts_has_no_token(client: TestClient, host: str) -> None:
    response = client.get("/", headers={"Host": host})
    assert "language-switcher" in response.text
    assert "csrf_token" not in response.text
    assert "set-cookie" not in response.headers


def test_changing_language_sets_the_cookie_and_goes_back(client: TestClient) -> None:
    response = client.post(
        "/language", data={"lang": PSEUDO, "next": "/somewhere?x=1"}, headers={"Host": TOWN}
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/somewhere?x=1"
    cookie = response.headers["set-cookie"]
    assert cookie.startswith(f"lang={PSEUDO};")
    for part in ("HttpOnly", "Max-Age=31536000", "Path=/", "SameSite=lax"):
        assert part in cookie
    assert "Secure" not in cookie  # plain HTTP in development


def test_cookie_is_secure_over_https(pseudo_catalogs: Catalogs) -> None:
    https = TestClient(
        create_app(catalogs=pseudo_catalogs), base_url="https://theold.town", follow_redirects=False
    )
    response = https.post("/language", data={"lang": "en"}, headers={"Host": APEX})
    assert "; Secure" in response.headers["set-cookie"]


def test_unknown_language_changes_nothing(client: TestClient) -> None:
    response = client.post("/language", data={"lang": "xx", "next": "/"}, headers={"Host": APEX})
    assert response.status_code == 303
    assert "set-cookie" not in response.headers


def test_language_route_is_not_on_unknown_hosts(client: TestClient) -> None:
    response = client.post("/language", data={"lang": "en"}, headers={"Host": "example.com"})
    assert response.status_code == 404


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        ("/photos/1?x=2", "/photos/1?x=2"),
        (None, "/"),
        ("", "/"),
        ("https://evil.example/", "/"),
        ("//evil.example/", "/"),
        ("/\\evil.example/", "/"),
        ("/a\\b", "/"),
        ("/a\r\nSet-Cookie: x=1", "/"),
        ("relative", "/"),
    ],
)
def test_safe_next(target: str | None, expected: str) -> None:
    assert safe_next(target) == expected


# --- Completeness check -------------------------------------------------------------


def test_check_passes_for_a_full_catalog(
    pseudo_catalogs: Catalogs, capsys: pytest.CaptureFixture[str]
) -> None:
    assert i18n_main(["check", "--dir", str(pseudo_catalogs.directory)]) == 0
    assert "(100%)" in capsys.readouterr().out


def test_check_fails_for_a_complete_catalog_with_a_missing_string(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    texts = [m.id for m in extract_messages() if m.id and isinstance(m.id, str)]
    almost = {text: pseudo(text) for text in texts if text != "Home"}
    write_catalogs(tmp_path, {"fr": True}, {"fr": almost})
    assert i18n_main(["check", "--dir", str(tmp_path)]) == 1
    err = capsys.readouterr().err
    assert "fr is marked complete but is not" in err
    assert "missing: Home" in err


def test_check_fails_for_a_complete_catalog_with_a_fuzzy_string(tmp_path: Path) -> None:
    write_catalogs(tmp_path, {"fr": True}, fuzzy={"fr": {"Home"}})
    assert i18n_main(["check", "--dir", str(tmp_path)]) == 1


def test_check_reports_an_incomplete_language_without_failing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_catalogs(tmp_path, {"fr": False}, {"fr": {"Home": "Accueil"}})
    assert i18n_main(["check", "--dir", str(tmp_path)]) == 0
    assert "in progress" in capsys.readouterr().out


def test_completeness_counts_strings_not_in_the_catalog(tmp_path: Path) -> None:
    catalogs = write_catalogs(tmp_path, {"fr": False}, {"fr": {"Home": "Accueil"}})
    (tmp_path / "fr" / "LC_MESSAGES" / "messages.po").unlink()
    result = completeness(catalogs, catalogs.languages["fr"])
    assert result.translated == 0
    assert len(result.missing) == result.total > 0


def test_fuzzy_translations_are_not_shown(tmp_path: Path) -> None:
    catalogs = write_catalogs(tmp_path, {"fr": True}, fuzzy={"fr": {"Home"}})
    _ = catalogs.translations("fr").gettext
    assert _("Home") == "Home"
    assert _("Dashboard") == pseudo("Dashboard")


# --- Catalog configuration ----------------------------------------------------------


@pytest.mark.parametrize(
    "toml",
    [
        '[fr]\nname = "Français"\ncomplete = true\n',  # no English
        '[en]\nname = "English"\ncomplete = false\n',  # English not complete
        '[en]\nname = "English"\ncomplete = true\n[FR]\nname = "x"\ncomplete = true\n',
        '[en]\nname = "English"\ncomplete = true\n[fr]\nname = "Français"\n',
        "not toml",
    ],
)
def test_bad_language_files_are_refused(tmp_path: Path, toml: str) -> None:
    (tmp_path / "languages.toml").write_text(toml, encoding="utf-8")
    with pytest.raises(LanguageConfigError):
        Catalogs(tmp_path)


def test_complete_language_without_a_catalog_fails_at_startup(tmp_path: Path) -> None:
    (tmp_path / "languages.toml").write_text(
        '[en]\nname = "English"\ncomplete = true\n[fr]\nname = "Français"\ncomplete = true\n',
        encoding="utf-8",
    )
    with pytest.raises(FileNotFoundError):
        Catalogs(tmp_path)


def test_shipped_catalogs_load() -> None:
    catalogs = Catalogs()
    assert catalogs.complete[0].code == "en"
    assert TEMPLATE_PATH.exists()


def test_update_template_writes_once(tmp_path: Path) -> None:
    path = tmp_path / "messages.pot"
    assert update_template(path, check=True) is True
    assert not path.exists()
    assert update_template(path) is True
    assert update_template(path, check=True) is False
