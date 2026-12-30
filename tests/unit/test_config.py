import shutil
from pathlib import Path

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from app.config import ConfigError, Settings, get_settings, load_settings
from app.main import create_app

REPO_ROOT = Path(__file__).resolve().parents[2]
ENV_EXAMPLE = REPO_ROOT / ".env.example"


def _write_env(path: Path, lines: dict[str, str]) -> Path:
    path.write_text("".join(f"{k}={v}\n" for k, v in lines.items()), encoding="utf-8")
    return path


# --- Loading -----------------------------------------------------------------


def test_loads_from_environment() -> None:
    settings = load_settings(env_file=None)
    assert settings.redis_url == "redis://localhost:6379/15"
    assert settings.base_domain == "theold.town"
    assert settings.admin_host == "admin.theold.town"
    assert settings.storage_backend == "local"


def test_loads_from_env_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for name in ("DATABASE_URL", "REDIS_URL", "SECRET_KEY", "ALTCHA_HMAC_KEY"):
        monkeypatch.delenv(name)
    env_file = _write_env(
        tmp_path / "custom.env",
        {
            "DATABASE_URL": "postgresql+asyncpg://u:p@db/x",
            "REDIS_URL": "redis://redis:6379/1",
            "SECRET_KEY": "s" * 32,
            "ALTCHA_HMAC_KEY": "a" * 32,
            "BASE_DOMAIN": "Example.ORG",
        },
    )
    settings = load_settings(env_file=env_file)
    assert settings.database_url == "postgresql+asyncpg://u:p@db/x"
    assert settings.base_domain == "example.org"


def test_environment_overrides_env_file(tmp_path: Path) -> None:
    env_file = _write_env(tmp_path / ".env", {"REDIS_URL": "redis://from-file:6379/0"})
    assert load_settings(env_file=env_file).redis_url == "redis://localhost:6379/15"


def test_empty_values_count_as_unset(tmp_path: Path) -> None:
    env_file = _write_env(tmp_path / ".env", {"SMTP_HOST": "", "SMTP_PORT": ""})
    settings = load_settings(env_file=env_file)
    assert settings.smtp_host is None
    assert settings.smtp_port == 587


def test_get_settings_is_cached() -> None:
    assert get_settings() is get_settings()


def test_search_radius_cannot_start_above_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SEARCH_RADIUS_METRES", "500")
    monkeypatch.setenv("SEARCH_MAX_RADIUS_METRES", "400")
    with pytest.raises(ConfigError, match="SEARCH_RADIUS_METRES cannot exceed SEARCH_MAX_RADIUS"):
        load_settings(env_file=None)


# --- Feature flags -------------------------------------------------------------

S3_ENV = {
    "STORAGE_BACKEND": "s3",
    "S3_ACCESS_KEY_ID": "id",
    "S3_SECRET_ACCESS_KEY": "secret",
    "S3_PRIVATE_BUCKET": "private",
    "S3_PUBLIC_BUCKET": "public",
    "CDN_BASE_URL": "https://media.example.org",
}

FLAG_CASES = [
    ("email_enabled", {"SMTP_HOST": "smtp.example.com", "SMTP_FROM": "a@example.com"}),
    ("vision_enabled", {"GOOGLE_CLOUD_VISION_API_KEY": "key"}),
    ("translation_enabled", {"GOOGLE_CLOUD_TRANSLATION_API_KEY": "key"}),
    ("s3_enabled", S3_ENV),
]


@pytest.mark.parametrize(("flag", "env"), FLAG_CASES)
def test_flag_off_without_its_keys(flag: str, env: dict[str, str]) -> None:
    assert getattr(load_settings(env_file=None), flag) is False


@pytest.mark.parametrize(("flag", "env"), FLAG_CASES)
def test_flag_on_with_its_keys(
    monkeypatch: pytest.MonkeyPatch, flag: str, env: dict[str, str]
) -> None:
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    settings = load_settings(env_file=None)
    assert getattr(settings, flag) is True
    others = [f for f, _ in FLAG_CASES if f != flag]
    assert not any(getattr(settings, f) for f in others)


# --- Validation ------------------------------------------------------------------


@pytest.mark.parametrize("name", ["DATABASE_URL", "REDIS_URL", "SECRET_KEY", "ALTCHA_HMAC_KEY"])
def test_missing_required_value_names_the_variable(
    monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    monkeypatch.delenv(name)
    with pytest.raises(ConfigError, match=rf"{name}: required but not set"):
        load_settings(env_file=None)


@pytest.mark.parametrize("name", ["SECRET_KEY", "ALTCHA_HMAC_KEY"])
def test_short_secret_is_refused(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    monkeypatch.setenv(name, "x" * 31)
    with pytest.raises(ConfigError, match=rf"{name}: must be at least 32 characters"):
        load_settings(env_file=None)


@pytest.mark.parametrize("subdomain", ["www", "WwW", "www.", " WWW. "])
def test_admin_subdomain_cannot_use_www(monkeypatch: pytest.MonkeyPatch, subdomain: str) -> None:
    monkeypatch.setenv("BASE_DOMAIN", "localhost")
    monkeypatch.setenv("ADMIN_SUBDOMAIN", subdomain)
    with pytest.raises(ConfigError, match="ADMIN_SUBDOMAIN: www redirects"):
        load_settings(env_file=None)


def test_s3_backend_without_keys_names_them(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STORAGE_BACKEND", "s3")
    monkeypatch.setenv("S3_ACCESS_KEY_ID", "id")
    with pytest.raises(ConfigError) as info:
        load_settings(env_file=None)
    message = str(info.value)
    for name in ("S3_SECRET_ACCESS_KEY", "S3_PRIVATE_BUCKET", "S3_PUBLIC_BUCKET", "CDN_BASE_URL"):
        assert name in message
    assert "S3_ACCESS_KEY_ID" not in message
    assert "must be different" not in message


def test_s3_requires_separate_buckets(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in S3_ENV.items():
        monkeypatch.setenv(name, value)
    settings = load_settings(env_file=None)
    assert settings.s3_private_bucket == "private"
    assert settings.s3_public_bucket == "public"

    monkeypatch.setenv("S3_PUBLIC_BUCKET", "private")
    with pytest.raises(
        ConfigError, match="S3_PRIVATE_BUCKET and S3_PUBLIC_BUCKET must be different"
    ):
        load_settings(env_file=None)


def test_local_storage_ignores_matching_s3_buckets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("S3_PRIVATE_BUCKET", "unused")
    monkeypatch.setenv("S3_PUBLIC_BUCKET", "unused")
    assert load_settings(env_file=None).storage_backend == "local"


def test_unknown_storage_backend_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STORAGE_BACKEND", "ftp")
    with pytest.raises(ConfigError, match="STORAGE_BACKEND"):
        load_settings(env_file=None)


def test_smtp_host_needs_sender(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    with pytest.raises(ConfigError, match="SMTP_FROM"):
        load_settings(env_file=None)


def test_dev_keys_refused_outside_localhost(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SECRET_KEY", "insecure-dev-key-for-local-development-only-0001")
    with pytest.raises(ConfigError, match="SECRET_KEY is the development key"):
        load_settings(env_file=None)
    monkeypatch.setenv("BASE_DOMAIN", "localhost")
    assert load_settings(env_file=None).base_domain == "localhost"


def test_secrets_are_hidden_in_repr() -> None:
    assert "test-secret-key" not in repr(load_settings(env_file=None))


# --- .env.example ------------------------------------------------------------------


def _example_names() -> set[str]:
    names = set()
    for line in ENV_EXAMPLE.read_text(encoding="utf-8").splitlines():
        if line and not line.startswith("#") and "=" in line:
            names.add(line.split("=", 1)[0].strip())
    return names


def test_env_example_lists_every_setting() -> None:
    assert _example_names() == {name.upper() for name in Settings.model_fields}


def test_app_starts_with_env_example_as_env(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)
    shutil.copy(ENV_EXAMPLE, tmp_path / ".env")  # the fixture already chdir'd here
    app = create_app()
    settings = app.state.settings
    assert settings.base_domain == "localhost"
    assert not (
        settings.email_enabled
        or settings.vision_enabled
        or settings.translation_enabled
        or settings.s3_enabled
    )


# --- FastAPI dependency ----------------------------------------------------------------


def _probe_app(app: FastAPI) -> TestClient:
    @app.get("/probe")
    def probe(settings: Settings = Depends(get_settings)) -> dict[str, str]:  # noqa: B008
        return {"base_domain": settings.base_domain}

    return TestClient(app)


def test_dependency_can_be_overridden() -> None:
    app = create_app()
    custom = load_settings(env_file=None).model_copy(update={"base_domain": "example.org"})
    app.dependency_overrides[get_settings] = lambda: custom
    assert _probe_app(app).get("/probe").json() == {"base_domain": "example.org"}


def test_settings_passed_to_create_app_reach_routes() -> None:
    custom = load_settings(env_file=None).model_copy(update={"base_domain": "example.net"})
    app = create_app(custom)
    assert _probe_app(app).get("/probe").json() == {"base_domain": "example.net"}
