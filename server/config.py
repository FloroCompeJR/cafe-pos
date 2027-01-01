"""Static configuration for CafePOS (server + discovery)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

APP_NAME = "CafePOS"
APP_TITLE = "CafePOS — Coffee Shop Point of Sale"
VERSION = "1.3.0"
PROTOCOL_VERSION = 1

# ---------------------------------------------------------------------------
# Developer / branding info (shown in the About screen, CLI --about, login
# credit line and docs). Change these to your own details if you fork the app.
# ---------------------------------------------------------------------------
APP_TAGLINE = "Coffee Shop POS"
DEVELOPER_NAME = "Floro Compe Jr."
DEVELOPER_EMAIL = "orolfcompe@gmail.com"
DEVELOPER_GITHUB = "FloroCompeJR"          # GitHub username (without @)
COPYRIGHT_YEAR = 2027
LICENSE_NAME = "Proprietary — All rights reserved"

DEFAULT_PORT = 8090
DEFAULT_DISCOVERY_PORT = 47800
DISCOVERY_MAGIC = "cafepos"

STAFF_ROLES = ("admin", "manager", "cashier", "barista", "server")
MANAGER_ROLES = ("admin", "manager")
CHECKOUT_ROLES = ("admin", "manager", "cashier")
ORDER_ROLES = ("admin", "manager", "cashier", "server")
KDS_ROLES = ("admin", "manager", "cashier", "barista", "server")
DEVICE_KINDS = ("main_pos", "tablet", "kds")

SESSION_HOURS = 12
PAIRING_CODE_MINUTES = 10


def default_data_dir() -> Path:
    env = os.environ.get("CAFEPOS_DATA_DIR")
    if env:
        return Path(env).expanduser()
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home())
        return Path(base) / "CafePOS"
    return Path.cwd() / "data"


@dataclass
class RuntimeConfig:
    data_dir: Path = field(default_factory=default_data_dir)
    host: str = "0.0.0.0"
    port: int = DEFAULT_PORT
    discovery_port: int = DEFAULT_DISCOVERY_PORT
    discovery_enabled: bool = True
    testing: bool = False
    seed_demo: bool = True

    @property
    def db_path(self) -> Path:
        return Path(self.data_dir) / "cafepos.db"

    @property
    def static_dir(self) -> Path:
        return Path(__file__).resolve().parent / "static"
