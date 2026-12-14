"""A short description of a browser, such as "Firefox on Windows", from `User-Agent`.

Stored with each session so the account settings page (M1.018) can show which
device a session belongs to. Only the browser family and operating system are kept,
never the full header, which carries version numbers and other details that help
fingerprint a person.
"""

from app.models.session import USER_AGENT_MAX_LENGTH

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
    browser = next((name for mark, name in _BROWSERS if mark in header), "Unknown browser")
    system = next((name for mark, name in _SYSTEMS if mark in header), "unknown system")
    return f"{browser} on {system}"[:USER_AGENT_MAX_LENGTH]
