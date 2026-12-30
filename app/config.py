"""Settings from the environment and `.env`.

Every deployment-specific value lives here. Optional services (S3 storage, email,
Google Cloud Vision, Google Cloud Translation) are switched on only by setting their
keys; the app runs fully without any of them. Check the `*_enabled` flags rather
than testing keys directly.

Environment variable names are the field names in upper case (`DATABASE_URL` for
`database_url`). Real environment variables take precedence over `.env`, and empty
values count as unset. `.env.example` documents every variable.
"""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import (
    AnyHttpUrl,
    Field,
    SecretStr,
    ValidationError,
    ValidationInfo,
    field_validator,
    model_validator,
)
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.proxy import Network, parse_networks
from app.rights import CreativeCommons

MIN_SECRET_LENGTH = 32

# Marks the throwaway keys in .env.example; refused anywhere but localhost.
DEV_KEY_MARKER = "insecure-dev-key"


class ConfigError(Exception):
    """Settings are missing or invalid. The message names the environment variables."""


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
    )

    # --- Sites -------------------------------------------------------------
    base_domain: str = "theold.town"
    admin_subdomain: str = "admin"
    source_code_url: AnyHttpUrl | None = None
    # Addresses whose X-Forwarded-* headers are believed: the reverse proxy.
    forwarded_allow_ips: str = "127.0.0.1"

    # --- Logging -------------------------------------------------------------
    # json: one JSON object per line (production); text: readable lines
    # (development). Unset: text when BASE_DOMAIN is localhost, otherwise json.
    log_format: Literal["json", "text"] | None = None
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    # --- Database and job broker ---------------------------------------------
    database_url: str
    redis_url: str

    # --- Secrets -------------------------------------------------------------
    secret_key: SecretStr
    altcha_hmac_key: SecretStr

    # --- Admin sessions --------------------------------------------------------
    # A session ends after this many minutes without a request, and in any case
    # this many hours after sign-in (app/auth/sessions.py).
    session_idle_minutes: int = Field(default=60, gt=0)
    session_lifetime_hours: int = Field(default=12, gt=0)

    # --- Municipalities ------------------------------------------------------
    # After a published municipality's subdomain is renamed, the old one redirects
    # (301) to the new one for this many days (app/admin/municipalities.py).
    subdomain_redirect_days: int = Field(default=365, gt=0)
    # A new municipality's official outline (app/places/): where it is looked up,
    # the margin around it that its first tile area adds, in metres, so streets on
    # the edge are not cut off, and the largest outline used (in km²; a bigger one
    # is more likely a wrong match than a town, and its area is drawn by hand).
    tigerweb_url: str = (
        "https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/"
        "Places_CouSub_ConCity_SubMCD/MapServer"
    )
    nominatim_url: str = "https://nominatim.openstreetmap.org"
    outline_buffer_metres: int = Field(default=200, ge=0, le=5000)
    outline_max_km2: int = Field(default=10_000, gt=0)

    # WebP's largest dimension is 16,383 pixels.
    max_image_edge: int = Field(default=2400, gt=0, le=16_383)
    max_image_bytes: int = Field(default=512 * 1024 * 1024, gt=0)
    max_image_pixels: int = Field(default=150_000_000, gt=0)

    # Only for new restorations and colorizations made by the project.
    derivative_license: CreativeCommons = CreativeCommons.CC0

    # --- Storage -------------------------------------------------------------
    storage_backend: Literal["local", "s3"] = "local"
    local_storage_dir: Path = Path("storage")
    s3_endpoint_url: str | None = None
    s3_region: str | None = None
    s3_access_key_id: str | None = None
    s3_secret_access_key: SecretStr | None = None
    s3_private_bucket: str | None = None
    s3_public_bucket: str | None = None
    cdn_base_url: str | None = None
    cloudflare_zone_id: str | None = Field(default=None, pattern=r"^[a-fA-F0-9]{32}$")
    cloudflare_purge_token: SecretStr | None = None

    # --- Map tiles -----------------------------------------------------------
    # The `pmtiles` program (scripts/install-pmtiles.py puts it in .venv), and the
    # folder of the daily Protomaps builds it cuts areas from (app/tiles/basemap.py).
    pmtiles_bin: str = "pmtiles"
    basemap_builds_url: str = "https://build.protomaps.com"
    basemap_local_file: Path | None = None
    # A municipality's tiles are cut to its tile areas up to this zoom (15 is the
    # basemap's most detailed; the map zooms further by enlarging it).
    tiles_max_zoom: int = Field(default=15, ge=0, le=15)
    # Limit the buffered first tile area and the total area drawn in Map settings.
    tile_areas_max_km2: int = Field(default=10_000, gt=0)
    # How old the latest generation attempt can be before checking for a newer build.
    tiles_refresh_days: int = Field(default=30, ge=0, le=3650)

    # --- Local address search ------------------------------------------------
    osm_extract_url: AnyHttpUrl = AnyHttpUrl(
        "https://download.geofabrik.de/north-america/us/michigan/michigan-latest.osm.pbf"
    )
    search_radius_metres: int = Field(default=400, gt=0)
    search_max_radius_metres: int = Field(default=1600, gt=0)
    search_min_photos: int = Field(default=5, gt=0)
    search_requests_per_minute: int = Field(default=60, gt=0)

    # --- Email (optional) ----------------------------------------------------
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_starttls: bool = True
    smtp_from: str | None = None

    # --- Google Cloud (optional) ---------------------------------------------
    google_cloud_vision_api_key: SecretStr | None = None
    google_cloud_translation_api_key: SecretStr | None = None

    @field_validator("osm_extract_url")
    @classmethod
    def _check_extract_url(cls, value: AnyHttpUrl) -> AnyHttpUrl:
        if (
            value.scheme != "https"
            or not (value.path or "").endswith(".pbf")
            or value.username
            or value.password
            or value.query is not None
            or value.fragment is not None
        ):
            raise ValueError("use a public HTTPS URL ending in .pbf")
        return value

    @field_validator("base_domain", "admin_subdomain")
    @classmethod
    def _normalize_host_part(cls, value: str) -> str:
        return value.strip().strip(".").lower()

    @field_validator("admin_subdomain")
    @classmethod
    def _check_admin_subdomain(cls, value: str) -> str:
        if value == "www":
            raise ValueError("www redirects to the base domain. Choose another subdomain.")
        return value

    @field_validator("log_format", "log_level", mode="before")
    @classmethod
    def _case_insensitive(cls, value: object, info: ValidationInfo) -> object:
        if isinstance(value, str):
            return value.upper() if info.field_name == "log_level" else value.lower()
        return value

    @field_validator("forwarded_allow_ips")
    @classmethod
    def _valid_networks(cls, value: str) -> str:
        try:
            parse_networks(value)
        except ValueError as exc:
            raise ValueError(
                f"must be IP addresses or networks, separated by commas ({exc})"
            ) from None
        return value

    @field_validator("cdn_base_url", "basemap_builds_url", "tigerweb_url", "nominatim_url")
    @classmethod
    def _strip_trailing_slash(cls, value: str | None) -> str | None:
        return value.rstrip("/") if value else value

    @field_validator("secret_key", "altcha_hmac_key")
    @classmethod
    def _long_enough(cls, value: SecretStr) -> SecretStr:
        if len(value.get_secret_value()) < MIN_SECRET_LENGTH:
            raise ValueError(f"must be at least {MIN_SECRET_LENGTH} characters")
        return value

    @model_validator(mode="after")
    def _check_combinations(self) -> "Settings":
        problems: list[str] = []

        if self.search_radius_metres > self.search_max_radius_metres:
            problems.append("SEARCH_RADIUS_METRES cannot exceed SEARCH_MAX_RADIUS_METRES")

        if self.base_domain != "localhost":
            for name in ("secret_key", "altcha_hmac_key"):
                secret: SecretStr = getattr(self, name)
                if DEV_KEY_MARKER in secret.get_secret_value():
                    problems.append(
                        f"{name.upper()} is the development key from .env.example; "
                        f"generate a new one for {self.base_domain}"
                    )

        if self.storage_backend == "s3":
            required = (
                "s3_access_key_id",
                "s3_secret_access_key",
                "s3_private_bucket",
                "s3_public_bucket",
                "cdn_base_url",
            )
            missing = [n.upper() for n in required if getattr(self, n) is None]
            if missing:
                problems.append(f"STORAGE_BACKEND=s3 also needs {', '.join(missing)}")
            if (
                self.s3_private_bucket is not None
                and self.s3_private_bucket == self.s3_public_bucket
            ):
                problems.append("S3_PRIVATE_BUCKET and S3_PUBLIC_BUCKET must be different")

        if (self.cloudflare_zone_id or self.cloudflare_purge_token) and not (
            self.cdn_base_url and self.cloudflare_zone_id and self.cloudflare_purge_token
        ):
            problems.append(
                "Cloudflare purge needs CDN_BASE_URL, CLOUDFLARE_ZONE_ID and CLOUDFLARE_PURGE_TOKEN"
            )

        if self.smtp_host is not None and self.smtp_from is None:
            problems.append("SMTP_HOST is set, so SMTP_FROM is needed too")

        if problems:
            raise ValueError("; ".join(problems))
        return self

    @property
    def osm_extract_file(self) -> Path:
        """Local input for address extraction, outside both media areas even with S3."""
        return self.local_storage_dir / "osm" / "region.osm.pbf"

    # --- Feature flags -------------------------------------------------------

    @property
    def s3_enabled(self) -> bool:
        return self.storage_backend == "s3"

    @property
    def email_enabled(self) -> bool:
        return self.smtp_host is not None

    @property
    def vision_enabled(self) -> bool:
        return self.google_cloud_vision_api_key is not None

    @property
    def translation_enabled(self) -> bool:
        return self.google_cloud_translation_api_key is not None

    @property
    def log_json(self) -> bool:
        """Whether log lines are JSON (see `log_format`)."""
        if self.log_format is None:
            return self.base_domain != "localhost"
        return self.log_format == "json"

    @property
    def forwarded_networks(self) -> list[Network] | None:
        """`FORWARDED_ALLOW_IPS` as networks; `None` means every address (`*`)."""
        return parse_networks(self.forwarded_allow_ips)

    @property
    def admin_host(self) -> str:
        return f"{self.admin_subdomain}.{self.base_domain}"

    @property
    def is_local_development(self) -> bool:
        """`BASE_DOMAIN=localhost`: plain HTTP, so cookies drop `Secure` (app/auth/cookies.py)."""
        return self.base_domain == "localhost"


def load_settings(env_file: Path | str | None = ".env") -> Settings:
    """Read settings, raising `ConfigError` with a message that names each bad variable."""
    try:
        return Settings(_env_file=env_file)
    except ValidationError as exc:
        raise ConfigError(_describe(exc)) from None


def _describe(exc: ValidationError) -> str:
    lines = ["Invalid configuration (set these in .env or the environment):"]
    for error in exc.errors():
        name = ".".join(str(part) for part in error["loc"]).upper()
        if error["type"] == "missing":
            lines.append(f"  {name}: required but not set")
        elif name:
            lines.append(f"  {name}: {_reason(error['msg'])}")
        else:
            lines.append(f"  {_reason(error['msg'])}")
    return "\n".join(lines)


def _reason(msg: str) -> str:
    return msg.removeprefix("Value error, ")


@lru_cache
def get_settings() -> Settings:
    """The app's settings, read once. A FastAPI dependency: override it in tests."""
    return load_settings()
