"""Minimale Config-shim voor de overgenomen NorthProt-code (api.py/audit.py)."""
import os
from pathlib import Path

from ..auth import STATE_DIR


class Config:
    def __init__(self) -> None:
        self.brightspace_url: str = os.environ.get("BRIGHTSPACE_URL", "https://leren.windesheim.nl").rstrip("/")
        self.lp_version: str = "1.57"
        self.le_version: str = "1.92"
        self.session_dir: Path = STATE_DIR
        self.download_dir: Path = Path(os.environ.get("WINDESHEIM_DOWNLOAD_DIR", STATE_DIR / "downloads"))

    @property
    def cookie_age_seconds(self) -> float | None:
        import time
        from ..auth import STATE
        return time.time() - STATE.stat().st_mtime if STATE.exists() else None
