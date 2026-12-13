"""Interface languages, their translation catalogs, and how complete each one is.

`app/i18n/languages.toml` lists the languages; `app/i18n/messages.pot` is the
template of every interface string, extracted from the code and templates; each
translation is `app/i18n/{locale}/LC_MESSAGES/messages.po` (`fr_CA` for `fr-CA`).
Catalogs are read from the `.po` files when the app starts, so there is no compile
step and no `.mo` file to keep in step. Fuzzy entries are not used.
"""

import io
import re
import tomllib
from dataclasses import dataclass, field
from gettext import NullTranslations
from pathlib import Path

from babel.messages.catalog import Catalog, Message
from babel.messages.mofile import write_mo
from babel.messages.pofile import read_po
from babel.support import Translations

I18N_DIR = Path(__file__).resolve().parent
LANGUAGES_FILE = "languages.toml"
TEMPLATE_FILE = "messages.pot"
DOMAIN = "messages"
SOURCE_LANGUAGE = "en"

_TAG = re.compile(r"^[a-z]{2,3}(-[A-Za-z0-9]{2,8})*$")


class LanguageConfigError(ValueError):
    """`languages.toml` is missing, malformed or lists an unusable language."""


@dataclass(frozen=True)
class Language:
    code: str
    """The language tag, as in `<html lang>` and the `lang` cookie: `en`, `fr-CA`."""
    name: str
    """The language's name, written in that language."""
    complete: bool

    @property
    def locale(self) -> str:
        """The catalog folder name: `fr_CA` for `fr-CA`."""
        return self.code.replace("-", "_")

    @property
    def is_source(self) -> bool:
        return self.code == SOURCE_LANGUAGE


@dataclass
class Catalogs:
    """The languages in `directory` and their translations."""

    directory: Path = I18N_DIR
    languages: dict[str, Language] = field(init=False)
    _translations: dict[str, NullTranslations] = field(init=False, default_factory=dict)

    def __post_init__(self) -> None:
        self.languages = read_languages(self.directory / LANGUAGES_FILE)
        for language in self.complete:
            self.translations(language.code)  # fail at startup, not on a visitor's page

    @property
    def complete(self) -> list[Language]:
        """The languages that may be offered, the source language first."""
        return [language for language in self.languages.values() if language.complete]

    def po_path(self, language: Language) -> Path:
        return self.directory / language.locale / "LC_MESSAGES" / f"{DOMAIN}.po"

    @property
    def template_path(self) -> Path:
        return self.directory / TEMPLATE_FILE

    def translations(self, code: str) -> NullTranslations:
        """The translations for language `code`; the source language's are a no-op."""
        if code not in self._translations:
            language = self.languages[code]
            if language.is_source:
                self._translations[code] = NullTranslations()
            else:
                self._translations[code] = _load(self.po_path(language))
        return self._translations[code]


def read_languages(path: Path) -> dict[str, Language]:
    """The languages listed in `path`, the source language first."""
    try:
        with path.open("rb") as file:
            data = tomllib.load(file)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise LanguageConfigError(f"{path}: {exc}") from None

    languages: dict[str, Language] = {}
    for code, entry in data.items():
        if not _TAG.match(code):
            raise LanguageConfigError(f"{path}: {code!r} is not a language tag like 'fr-CA'")
        if (
            not isinstance(entry, dict)
            or not isinstance(entry.get("name"), str)
            or not isinstance(entry.get("complete"), bool)
        ):
            raise LanguageConfigError(f"{path}: [{code}] needs name (text) and complete (bool)")
        languages[code] = Language(code, entry["name"], entry["complete"])

    source = languages.pop(SOURCE_LANGUAGE, None)
    if source is None or not source.complete:
        raise LanguageConfigError(f"{path}: [{SOURCE_LANGUAGE}] must be listed as complete")
    return {SOURCE_LANGUAGE: source, **languages}


def _load(po_path: Path) -> NullTranslations:
    with po_path.open("rb") as file:
        catalog = read_po(file, domain=DOMAIN)
    buffer = io.BytesIO()
    write_mo(buffer, catalog, use_fuzzy=False)
    buffer.seek(0)
    return Translations(buffer, domain=DOMAIN)


# --- Completeness ---------------------------------------------------------------


@dataclass(frozen=True)
class Completeness:
    """How much of the template a language's catalog translates."""

    language: Language
    total: int
    missing: list[str]
    """Strings with no translation (or no catalog at all)."""
    fuzzy: list[str]
    """Strings whose translation is marked fuzzy: a guess that needs review."""

    @property
    def translated(self) -> int:
        return self.total - len(self.missing) - len(self.fuzzy)

    @property
    def percent(self) -> float:
        return 100.0 if self.total == 0 else 100.0 * self.translated / self.total

    @property
    def ok(self) -> bool:
        """Every string is translated and none is fuzzy."""
        return not self.missing and not self.fuzzy


def completeness(catalogs: Catalogs, language: Language) -> Completeness:
    """Compare `language`'s catalog with the template. The source language is always
    complete. A missing catalog counts every string as missing."""
    template = _read(catalogs.template_path)
    messages = [message for message in template if message.id]
    if language.is_source:
        return Completeness(language, len(messages), [], [])

    po_path = catalogs.po_path(language)
    catalog = _read(po_path) if po_path.exists() else Catalog()
    missing: list[str] = []
    fuzzy: list[str] = []
    for message in messages:
        found = catalog.get(message.id, message.context)
        label = _label(message)
        if found is None or not _is_translated(found, catalog.num_plurals):
            missing.append(label)
        elif found.fuzzy:
            fuzzy.append(label)
    return Completeness(language, len(messages), missing, fuzzy)


def _read(path: Path) -> Catalog:
    with path.open("rb") as file:
        return read_po(file, domain=DOMAIN)


def _is_translated(message: Message, num_plurals: int) -> bool:
    if isinstance(message.string, (list, tuple)):
        forms = list(message.string)
        return len(forms) >= num_plurals and all(forms[:num_plurals])
    return bool(message.string)


def _label(message: Message) -> str:
    text = message.id[0] if isinstance(message.id, (list, tuple)) else message.id
    return f"{message.context}|{text}" if message.context else str(text)
