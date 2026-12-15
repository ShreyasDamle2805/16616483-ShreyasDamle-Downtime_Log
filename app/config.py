"""Local configuration. Values come from the environment or an ignored .env file."""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SHIFT_CODES = ("A", "B", "C")
TAXONOMY_VERSION = "v3"
PLANT_ID = "UNIT2"
SESSION_HOURS = 24


def _load_env_file() -> None:
    path = ROOT / ".env"
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


_load_env_file()


def db_path() -> Path:
    raw = os.environ.get("APP_DB_PATH", "data/downtime.db")
    path = Path(raw)
    return path if path.is_absolute() else ROOT / path


def app_secret() -> str:
    return os.environ.get("APP_SECRET", "dev-only-insecure-secret-change-me")


def cookie_secure() -> bool:
    return os.environ.get("COOKIE_SECURE", "1") != "0"
