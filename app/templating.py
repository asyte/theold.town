"""Jinja templates and static files.

Templates live in `app/templates/`: a root layout (`base.html`) that every page
shares, with `public/base.html` and `admin/base.html` on top of it. Render a page
with `templates.TemplateResponse(request, "public/home.html", {...})`; every page
gets `site` (from `app/hosts.py`), `lang` (the page's language tag), `text_dir`,
`languages` (for the language switcher) and `translations`.

Every form that posts on the admin host includes `{{ csrf_field() }}`, the hidden
field with its CSRF token (`app/auth/csrf.py`); without it the post is refused with
403. On the public sites it renders nothing.

Templates mark text for translation with `{{ _("...") }}` or `{% trans %}`
(`app/i18n/`); the Jinja i18n extension looks up each string in the request's
language, with `{% trans %}` blocks trimmed of surrounding whitespace.

Admin pages also get `nav_items(request)` (the navigation, `app/admin/nav.py`) and
`query_url(query, **changes)` (a link to the same page with other query parameters,
for sorting and pagination); their shared macros are in
`app/templates/admin/macros.html`.

Static files are served from `app/static/` at `/static/`. Link to them with
`static_url("css/base.css")` in a template: the URL carries a hash of the file
(`?v=...`), so a changed file gets a new URL and browsers may keep each version for
a year. A request with an old or missing hash still gets the file, but with
`Cache-Control: no-cache`, so it is never kept stale.
"""

import hashlib
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from fastapi import Request
from fastapi.templating import Jinja2Templates
from jinja2 import Environment, FileSystemLoader, pass_context, select_autoescape
from jinja2.runtime import Context
from markupsafe import Markup
from starlette.exceptions import HTTPException
from starlette.responses import Response
from starlette.staticfiles import StaticFiles
from starlette.types import Receive, Scope, Send

from app.admin.nav import nav_items
from app.auth.csrf import csrf_field
from app.hosts import SiteKind
from app.i18n.web import current_language, translations
from app.public import POLICIES

APP_DIR = Path(__file__).resolve().parent
TEMPLATES_DIR = APP_DIR / "templates"
STATIC_DIR = APP_DIR / "static"
STATIC_PREFIX = "/static"

IMMUTABLE = "public, max-age=31536000, immutable"
REVALIDATE = "no-cache"

# Languages written right to left, by primary language subtag.
_RTL_LANGUAGES = frozenset({"ar", "fa", "he", "ur", "yi", "ps", "sd", "ug", "dv"})

_versions: dict[str, tuple[int, int, str]] = {}


def text_direction(lang: str) -> str:
    """`rtl` or `ltr`, for the `dir` attribute of a page in language `lang`."""
    return "rtl" if lang.split("-")[0].lower() in _RTL_LANGUAGES else "ltr"


def _file_version(full_path: str, stat_result: os.stat_result) -> str:
    """A short hash of the file's contents, recomputed only when the file changes."""
    cached = _versions.get(full_path)
    if cached and cached[:2] == (stat_result.st_mtime_ns, stat_result.st_size):
        return cached[2]
    with open(full_path, "rb") as file:
        digest = hashlib.sha256(file.read()).hexdigest()[:12]
    _versions[full_path] = (stat_result.st_mtime_ns, stat_result.st_size, digest)
    return digest


def static_url(path: str) -> str:
    """The URL of a file in `app/static/`, with its content hash. A missing file
    raises `FileNotFoundError`, so a typo in a template shows up at once."""
    root = os.path.realpath(STATIC_DIR)
    full_path = os.path.realpath(os.path.join(root, path))
    if os.path.commonpath([full_path, root]) != root:
        raise ValueError(f"{path!r} is outside the static folder")
    stat_result = os.stat(full_path)
    return f"{STATIC_PREFIX}/{path}?v={_file_version(full_path, stat_result)}"


class StaticAssets(StaticFiles):
    """`StaticFiles` with cache headers that follow the `?v=` hash, served only on
    the app's own sites (404 on unknown hosts, like every other page)."""

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        site = scope.get("state", {}).get("site")
        if site is None or site.kind is SiteKind.UNKNOWN:
            raise HTTPException(status_code=404)
        await super().__call__(scope, receive, send)

    def file_response(
        self,
        full_path: Any,
        stat_result: os.stat_result,
        scope: Scope,
        status_code: int = 200,
    ) -> Response:
        response = super().file_response(full_path, stat_result, scope, status_code)
        requested = Request(scope).query_params.get("v")
        current = _file_version(str(full_path), stat_result)
        response.headers["Cache-Control"] = IMMUTABLE if requested == current else REVALIDATE
        return response


def query_url(query: Mapping[str, Any] | None = None, **changes: Any) -> str:
    """A link to this page with the query parameters `query`, changed by `changes`:
    `query_url(filters, page=2)` gives `?action=published&page=2`. Empty values are
    left out; the result is `?` alone when nothing is left."""
    params = {**(query or {}), **changes}
    values = {key: value for key, value in params.items() if value not in ("", None)}
    return "?" + urlencode(values, doseq=True)


def _page_context(request: Request) -> dict[str, Any]:
    lang = current_language(request)
    return {
        "site": getattr(request.state, "site", None),
        "lang": lang,
        "text_dir": text_direction(lang),
        "languages": getattr(request.state, "languages", []),
        "translations": translations(request),
    }


# The page's translations come from its context (`_page_context`), so one shared
# environment serves every language. Jinja passes the context to these because
# they are marked `pass_context`.


@pass_context
def _csrf_field(context: Context) -> Markup:
    return csrf_field(context["request"])


@pass_context
def _gettext(context: Context, message: str) -> str:
    return context["translations"].gettext(message)  # type: ignore[no-any-return]


@pass_context
def _ngettext(context: Context, singular: str, plural: str, n: int) -> str:
    return context["translations"].ngettext(singular, plural, n)  # type: ignore[no-any-return]


@pass_context
def _pgettext(context: Context, msgctxt: str, message: str) -> str:
    return context["translations"].pgettext(msgctxt, message)  # type: ignore[no-any-return]


@pass_context
def _npgettext(context: Context, msgctxt: str, singular: str, plural: str, n: int) -> str:
    found = context["translations"].npgettext(msgctxt, singular, plural, n)
    return found  # type: ignore[no-any-return]


def _environment() -> Environment:
    env = Environment(
        loader=FileSystemLoader(TEMPLATES_DIR),
        autoescape=select_autoescape(),
        trim_blocks=True,
        lstrip_blocks=True,
        extensions=["jinja2.ext.i18n"],
    )
    env.policies["ext.i18n.trimmed"] = True
    # Added to the environment by the i18n extension, so unknown to mypy.
    i18n_env: Any = env
    i18n_env.install_gettext_callables(
        _gettext, _ngettext, newstyle=True, pgettext=_pgettext, npgettext=_npgettext
    )
    env.globals["static_url"] = static_url
    env.globals["csrf_field"] = _csrf_field
    env.globals["nav_items"] = nav_items
    env.globals["query_url"] = query_url
    env.globals["policies"] = POLICIES
    return env


templates = Jinja2Templates(env=_environment(), context_processors=[_page_context])
