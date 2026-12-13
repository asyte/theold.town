"""Interface translation (gettext through Babel).

English is the source language. Mark strings for translation:

- in templates: `{{ _("Page not found") }}`, or `{% trans %}...{% endtrans %}` for
  text with variables or plurals;
- in Python, where the request is at hand: `_ = gettext(request)` then
  `_("Page not found")`;
- in Python, where the text is defined before any request (a table of messages):
  `N_("Page not found")` marks it for extraction only; translate it when rendering.

`catalogs.py` reads the languages and catalogs, `negotiation.py` chooses a page's
language, `web.py` connects both to requests. `python -m app.i18n` extracts strings
and checks that complete catalogs are complete; CONTRIBUTING.md has the workflow.
"""

from app.i18n.catalogs import SOURCE_LANGUAGE, Catalogs, Language
from app.i18n.web import current_language, gettext, translations


def N_(message: str) -> str:
    """Mark `message` for extraction without translating it."""
    return message


__all__ = [
    "N_",
    "SOURCE_LANGUAGE",
    "Catalogs",
    "Language",
    "current_language",
    "gettext",
    "translations",
]
