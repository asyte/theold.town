"""The public footer offers the source of the deployed revision."""

import subprocess
from functools import cache
from pathlib import Path

from app.config import ConfigError


@cache
def checkout_source_url() -> str:
    """Resolve the checkout once at startup. Never link to a moving branch."""
    root = Path(__file__).resolve().parents[2]
    if (root / ".git").exists():
        try:
            revision = subprocess.check_output(
                ["git", "rev-parse", "--verify", "HEAD"],  # noqa: S607 (fixed Git command)
                cwd=root,
                text=True,
                timeout=5,
            ).strip()
        except (OSError, subprocess.SubprocessError) as exc:
            raise ConfigError("Cannot read Git revision. Set SOURCE_CODE_URL.") from exc
        return f"https://github.com/asyte/theold.town/tree/{revision}"
    raise ConfigError("Set SOURCE_CODE_URL to the source of this build outside a Git checkout.")
