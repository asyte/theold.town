import pytest

from devdb import DbTarget, DevDbError, parse_database_url, quote_ident, quote_literal


def test_parse_database_url_reads_every_part() -> None:
    target = parse_database_url("postgresql+asyncpg://app:s%40cret@localhost:5433/theoldtown")
    assert target == DbTarget(
        host="localhost", port=5433, user="app", password="s@cret", database="theoldtown"
    )
    assert target.databases == ("theoldtown", "theoldtown_test")


def test_parse_database_url_defaults_port() -> None:
    assert parse_database_url("postgresql://a:b@127.0.0.1/db").port == 5432


@pytest.mark.parametrize(
    ("url", "message"),
    [
        ("mysql://a:b@localhost/db", "postgresql://"),
        ("postgresql://localhost/db", "user name and password"),
        ("postgresql://a:b@localhost/", "database name"),
        ("postgresql://a:b@db.example.com/db", "local database"),
    ],
)
def test_parse_database_url_rejects(url: str, message: str) -> None:
    with pytest.raises(DevDbError, match=message):
        parse_database_url(url)


def test_quoting_doubles_quote_characters() -> None:
    assert quote_ident('we"ird') == '"we""ird"'
    assert quote_literal("it's") == "'it''s'"
