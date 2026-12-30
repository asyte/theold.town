"""US street addresses, shared by visitor input, OSM tags and photo metadata."""

import re
from dataclasses import dataclass

_DIRECTIONS = {
    "north": "n",
    "south": "s",
    "east": "e",
    "west": "w",
    "northeast": "ne",
    "northwest": "nw",
    "southeast": "se",
    "southwest": "sw",
}
_TYPES = {
    "street": "st",
    "avenue": "ave",
    "boulevard": "blvd",
    "road": "rd",
    "drive": "dr",
    "lane": "ln",
    "court": "ct",
    "circle": "cir",
    "place": "pl",
    "parkway": "pkwy",
    "highway": "hwy",
    "terrace": "ter",
    "trail": "trl",
    "square": "sq",
    "way": "way",
}
_DIRECTIONS.update({v: v for v in _DIRECTIONS.values()})
_TYPES.update({v: v for v in _TYPES.values()})
_ORDINALS = [
    "zeroth",
    "first",
    "second",
    "third",
    "fourth",
    "fifth",
    "sixth",
    "seventh",
    "eighth",
    "ninth",
    "tenth",
    "eleventh",
    "twelfth",
    "thirteenth",
    "fourteenth",
    "fifteenth",
    "sixteenth",
    "seventeenth",
    "eighteenth",
    "nineteenth",
]
_TENS = ["twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]
_NUMBERS = {word: str(i) for i, word in enumerate(_ORDINALS)}
for _i, _ten in enumerate(_TENS, 2):
    _NUMBERS[_ten[:-1] + "ieth"] = str(_i * 10)
    for _j in range(1, 10):
        _NUMBERS[f"{_ten} {_ORDINALS[_j]}"] = str(_i * 10 + _j)

_UNIT = re.compile(r"#|\b(?:apt|apartment|suite|ste|unit|floor|fl|room|rm)\b(?=\s*\S)")
_HOUSE = re.compile(r"[0-9]+[a-z]?")


@dataclass(frozen=True)
class Address:
    number: str
    name: str
    direction: str
    suffix: str


def normalize_address(value: str, *, street_only: bool = False) -> Address:
    """Keep house numbers separate so a typo never changes the requested number."""
    value = value.casefold().translate(str.maketrans("", "", ".'\u2019"))
    value = _UNIT.split(value.partition(",")[0], maxsplit=1)[0]
    words = re.findall(r"[^\W_]+", value)
    number = ""
    if not street_only and words and _HOUSE.fullmatch(words[0]):
        number = words.pop(0)

    # A type or direction can itself be the name (West Street, Avenue Road).
    direction = suffix = ""
    if len(words) > 1 and words[-1] in _DIRECTIONS:
        direction = _DIRECTIONS[words.pop()]
    if len(words) > 1 and words[-1] in _TYPES:
        suffix = _TYPES[words.pop()]
    if len(words) > 1 and not direction and words[0] in _DIRECTIONS:
        direction = _DIRECTIONS[words.pop(0)]
    name = " ".join(words)
    name = _NUMBERS.get(name, re.sub(r"^([0-9]+)(st|nd|rd|th)$", r"\1", name))
    return Address(number, name, direction, suffix)
