"""The User model without a database: table shape and what it lets reach the logs."""

import uuid

from sqlalchemy import CheckConstraint, Index
from sqlalchemy.dialects import postgresql

from app.db import Base
from app.models.user import User, UserRole


def test_user_table_is_registered() -> None:
    # Imported through app.models, so Alembic autogenerate sees it.
    import app.models  # noqa: F401

    assert Base.metadata.tables["app_user"] is User.__table__


def test_representative_needs_a_municipality_in_the_schema() -> None:
    checks = {
        str(c.name): str(c.sqltext)
        for c in User.__table__.constraints
        if isinstance(c, CheckConstraint)
    }
    rule = checks["ck_app_user_municipality_matches_role"]
    assert rule == "(role = 'representative') = (municipality_id IS NOT NULL)"


def test_email_index_is_unique_on_lowercase() -> None:
    (index,) = (i for i in User.__table__.indexes if i.name == "uq_app_user_email_lower")
    assert isinstance(index, Index)
    assert index.unique
    compiled = str(index.expressions[0].compile(dialect=postgresql.dialect()))
    assert compiled == "lower(app_user.email)"


def test_email_is_compares_lowercase() -> None:
    clause = User.email_is("Admin@Example.ORG")
    compiled = clause.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})
    assert str(compiled) == "lower(app_user.email) = 'admin@example.org'"


def test_role_values() -> None:
    assert [role.value for role in UserRole] == ["admin", "representative"]


def test_repr_leaves_out_personal_data() -> None:
    user = User(id=uuid.uuid4(), email="admin@example.org", display_name="Pat", role=UserRole.ADMIN)
    text = repr(user)
    assert "admin@example.org" not in text
    assert "Pat" not in text
    assert str(user.id) in text
