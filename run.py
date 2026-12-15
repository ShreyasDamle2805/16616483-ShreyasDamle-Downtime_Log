"""Start the local HTTPS server on port 8080.

Usage:
    python run.py

On first run this creates an ignored .env with a random audit secret, generates
an ignored self-signed certificate in certs/, and seeds data/downtime.db.
"""

from __future__ import annotations

import os
import secrets
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent

if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _ensure_env() -> None:
    env_file = ROOT / ".env"
    if env_file.exists():
        return
    env_file.write_text(
        "\n".join(
            [
                f"APP_SECRET={secrets.token_urlsafe(48)}",
                "APP_DB_PATH=data/downtime.db",
                "COOKIE_SECURE=1",
                "",
            ]
        ),
        encoding="utf-8",
    )
    print("Created .env with a random APP_SECRET (ignored by Git).")


def main() -> int:
    _ensure_env()
    from app.config import db_path  # noqa: E402

    cert_dir = ROOT / "certs"
    cert_path = cert_dir / "cert.pem"
    key_path = cert_dir / "key.pem"
    if not cert_path.exists() or not key_path.exists():
        subprocess.run([sys.executable, str(ROOT / "scripts" / "make_cert.py")], check=True)
    if not db_path().exists():
        subprocess.run([sys.executable, str(ROOT / "scripts" / "init_db.py")], check=True)

    import uvicorn  # noqa: E402

    port = int(os.environ.get("PORT", "8080"))
    print(f"Starting HTTPS server at https://localhost:{port} (LAN: https://<this-machine-ip>:{port})")
    uvicorn.run(
        "app.main:app",
        host="0.0.0.0",
        port=port,
        ssl_certfile=str(cert_path),
        ssl_keyfile=str(key_path),
        log_level="info",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
