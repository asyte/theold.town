"""Choosing the language of a page.

The order is: the visitor's explicit choice (the `lang` cookie), then their
browser's `Accept-Language` header, then the default. Only allowed languages are
ever chosen: for now every complete language; M2.001 narrows the list to a
municipality's languages.
"""

from collections.abc import Sequence

MAX_ACCEPT_LANGUAGE_ENTRIES = 32
"""Entries of `Accept-Language` looked at; the rest are ignored."""


def parse_accept_language(header: str | None) -> list[str]:
    """The language tags in an `Accept-Language` header, most preferred first.

    Entries with `q=0`, the `*` wildcard and malformed entries are dropped; equal
    weights keep the header's order.
    """
    if not header:
        return []
    weighted: list[tuple[float, int, str]] = []
    for position, entry in enumerate(header.split(",")[:MAX_ACCEPT_LANGUAGE_ENTRIES]):
        tag, *params = (part.strip() for part in entry.split(";"))
        if not tag or tag == "*" or not all(c.isalnum() or c == "-" for c in tag):
            continue
        quality = 1.0
        for param in params:
            name, _, value = param.partition("=")
            if name.strip().lower() == "q":
                try:
                    quality = float(value)
                except ValueError:
                    quality = -1.0
        if 0.0 < quality <= 1.0:
            weighted.append((-quality, position, tag))
    return [tag for _, _, tag in sorted(weighted)]


def match_language(tag: str, allowed: Sequence[str]) -> str | None:
    """The allowed language for `tag`, compared without regard to case.

    An exact match wins; then `tag` is shortened one subtag at a time (`fr-CA` finds
    `fr`); then the first allowed language that is a more specific form of what is
    left (`fr` finds `fr-CA`).
    """
    by_lower = {code.lower(): code for code in allowed}
    wanted = tag.lower()
    while wanted:
        if wanted in by_lower:
            return by_lower[wanted]
        wanted = wanted.rpartition("-")[0]
    primary = tag.lower().split("-")[0]
    for code in allowed:
        if code.lower().startswith(primary + "-"):
            return code
    return None


def select_language(
    cookie: str | None, accept_language: str | None, allowed: Sequence[str], default: str
) -> str:
    """The language of a page: the cookie if it names an allowed language, else the
    best match for `Accept-Language`, else `default`."""
    if cookie:
        by_lower = {code.lower(): code for code in allowed}
        if chosen := by_lower.get(cookie.strip().lower()):
            return chosen
    for tag in parse_accept_language(accept_language):
        if matched := match_language(tag, allowed):
            return matched
    return default
