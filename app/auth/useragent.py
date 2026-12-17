"""A short description of a browser, such as "Firefox on Windows", from `User-Agent`.

Stored with each session so the account settings page (M1.018) can show which
device a session belongs to. Only the browser family and operating system are kept,
never the full header, which carries version numbers and other details that help
fingerprint a person.
"""

from collections.abc import Callable

from app.i18n import N_
from app.models.session import USER_AGENT_MAX_LENGTH

_UNKNOWN_BROWSER = N_("Unknown browser")
_UNKNOWN_SYSTEM = N_("unknown system")

# Checked in order: several browsers name others in their header (Edge says
# "Chrome" and "Safari", Chrome says "Safari").
_BROWSERS = (
    ("Edg/", "Edge"),
    ("EdgiOS/", "Edge"),
    ("EdgA/", "Edge"),
    ("OPR/", "Opera"),
    ("SamsungBrowser/", "Samsung Internet"),
    ("Firefox/", "Firefox"),
    ("FxiOS/", "Firefox"),
    ("CriOS/", "Chrome"),
    ("Chrome/", "Chrome"),
    ("Safari/", "Safari"),
)

_SYSTEMS = (
    ("iPhone", "iOS"),
    ("iPad", "iPadOS"),
    ("Android", "Android"),
    ("CrOS", "ChromeOS"),
    ("Windows", "Windows"),
    ("Macintosh", "macOS"),
    ("Mac OS X", "macOS"),
    ("Linux", "Linux"),
)


def summarize(header: str | None) -> str | None:
    """`Browser on System`, with "Unknown browser" or "unknown system" for a part
    not recognised; None without a header."""
    if not header:
        return None
    browser = next((name for mark, name in _BROWSERS if mark in header), _UNKNOWN_BROWSER)
    system = next((name for mark, name in _SYSTEMS if mark in header), _UNKNOWN_SYSTEM)
    return f"{browser} on {system}"[:USER_AGENT_MAX_LENGTH]


def describe(summary: str | None, _: Callable[[str], str]) -> str:
    """Render a stored English summary in the account page's current language."""
    if not summary:
        return _(_UNKNOWN_BROWSER)
    browser, separator, system = summary.partition(" on ")
    if not separator:
        return summary
    # Translators: A signed-in device, for example "Firefox on Windows".
    return _("%(browser)s on %(system)s") % {
        "browser": _(_UNKNOWN_BROWSER) if browser == _UNKNOWN_BROWSER else browser,
        "system": _(_UNKNOWN_SYSTEM) if system == _UNKNOWN_SYSTEM else system,
    }
