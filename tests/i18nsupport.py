"""Test catalogs built from the app's extracted interface strings."""

import re
from pathlib import Path

from babel.messages.catalog import Catalog
from babel.messages.pofile import write_po

from app.i18n import Catalogs
from app.i18n.extract import extract_messages, render_template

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
