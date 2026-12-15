"""Snapshots and diffs for the activity log (app/activity.py), without the database."""

import datetime as dt
import decimal
import uuid

import pytest
from geoalchemy2 import WKBElement, WKTElement

from app.activity import diff, snapshot, to_json
from app.models.activity import ActivityAction
from app.models.user import User, UserRole


def make_user() -> User:
    return User(
        id=uuid.UUID("00000000-0000-4000-8000-000000000001"),
        email="rep@example.org",
        display_name="Rep",
        role=UserRole.REPRESENTATIVE,
        municipality_id=uuid.UUID("00000000-0000-4000-8000-000000000002"),
        password_hash="$argon2id$secret",
        is_active=True,
        created_at=dt.datetime(2026, 12, 1, tzinfo=dt.UTC),
        updated_at=dt.datetime(2026, 12, 2, tzinfo=dt.UTC),
    )


def test_a_snapshot_holds_the_columns_as_json() -> None:
    assert snapshot(make_user()) == {
        "id": "00000000-0000-4000-8000-000000000001",
        "email": "rep@example.org",
        "display_name": "Rep",
        "role": "representative",
        "municipality_id": "00000000-0000-4000-8000-000000000002",
        "is_active": True,
    }


def test_a_snapshot_leaves_out_secrets_and_timestamps() -> None:
    taken = snapshot(make_user())
    assert "password_hash" not in taken
    assert "created_at" not in taken and "updated_at" not in taken


def test_a_snapshot_leaves_out_fields_not_loaded() -> None:
    user = User(email="a@example.org")
    assert snapshot(user) == {"email": "a@example.org"}


def test_the_diff_keeps_only_changed_fields() -> None:
    user = make_user()
    before = snapshot(user)
    user.display_name = "Representative"
    user.is_active = False
    assert diff(before, snapshot(user)) == (
        {"display_name": "Rep", "is_active": True},
        {"display_name": "Representative", "is_active": False},
    )


def test_the_diff_of_an_unchanged_thing_is_empty() -> None:
    user = make_user()
    assert diff(snapshot(user), snapshot(user)) == ({}, {})


def test_the_diff_ignores_fields_only_one_snapshot_holds() -> None:
    assert diff({"a": 1, "b": 2}, {"b": 3, "c": 4}) == ({"b": 2}, {"b": 3})


def test_values_become_json() -> None:
    moment = dt.datetime(2026, 12, 14, 9, 30, tzinfo=dt.UTC)
    assert to_json(moment) == "2026-12-14T09:30:00+00:00"
    assert to_json(dt.date(1925, 6, 1)) == "1925-06-01"
    assert to_json(decimal.Decimal("1.50")) == "1.50"
    assert to_json(ActivityAction.PUBLISHED) == "published"
    assert to_json(["en", "fr"]) == ["en", "fr"]
    assert to_json({"zoom": 15, "tags": ("a",)}) == {"zoom": 15, "tags": ["a"]}
    point = WKTElement("POINT(-76.1 45.6)", srid=4326)
    assert to_json(point) == {"srid": 4326, "wkt": "POINT(-76.1 45.6)"}
    binary = WKBElement(bytes.fromhex("0101000000000000000000f03f0000000000000040"), srid=4326)
    assert to_json(binary) == {
        "srid": 4326,
        "wkb": "0101000000000000000000f03f0000000000000040",
    }


def test_an_unknown_type_is_refused() -> None:
    with pytest.raises(TypeError, match="object"):
        to_json(object())
