import pytest

from app.geocoding.normalize import normalize_address


@pytest.mark.parametrize(
    ("entered", "expected"),
    [
        ("123 n. saginaw street", "123 N Saginaw St"),
        ("  123 NORTH Saginaw St., Apt. 5", "123 N Saginaw St"),
        ("2 First Avenue #4B", "2 1st Ave"),
        ("1st Ave", "First Avenue"),
        ("5 w. twenty-first blvd. unit 2", "5 West 21st Boulevard"),
        ("12a O'Neil Road, Pontiac, MI", "12A ONEIL RD"),
        ("Southwest 20th Street", "S.W. Twentieth St."),
        ("Huron Street East Suite 10", "E. Huron St"),
        ("12 West Street", "12 West St."),
    ],
)
def test_normalize_address(entered: str, expected: str) -> None:
    assert normalize_address(entered) == normalize_address(expected)


def test_house_direction_and_ordinal_stay_distinct() -> None:
    key = normalize_address("12 W First St.")
    assert key != normalize_address("12 E First St.")
    assert key != normalize_address("12 W Second St.")
    assert key != normalize_address("13 W First St.")
    assert key != normalize_address("12 W First Ave")
    assert normalize_address("1st Ave").number == ""
