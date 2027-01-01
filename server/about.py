"""About / credits / legal / open-source license information."""
from __future__ import annotations

from .config import (
    APP_NAME,
    APP_TAGLINE,
    COPYRIGHT_YEAR,
    DEVELOPER_EMAIL,
    DEVELOPER_GITHUB,
    DEVELOPER_NAME,
    LICENSE_NAME,
    VERSION,
)

LEGAL_LINES = [
    "Unauthorized copying, changing, distribution or resale of this software is prohibited without written permission.",
    'This software is provided "as is" without warranty of any kind.',
]

# Third-party components bundled with or used by CafePOS.
OPEN_SOURCE = [
    {"component": "FastAPI", "license": "MIT", "url": "https://fastapi.tiangolo.com", "use": "HTTP API framework"},
    {"component": "Starlette", "license": "BSD-3-Clause", "url": "https://www.starlette.io", "use": "Web framework / WebSockets"},
    {"component": "Uvicorn", "license": "BSD-3-Clause", "url": "https://www.uvicorn.org", "use": "ASGI server"},
    {"component": "Pydantic", "license": "MIT", "url": "https://docs.pydantic.dev", "use": "Data validation"},
    {"component": "websockets", "license": "BSD-3-Clause", "url": "https://websockets.readthedocs.io", "use": "WebSocket protocol"},
    {"component": "noVNC", "license": "MPL-2.0", "url": "https://github.com/novnc/noVNC", "use": "Browser VNC client (bundled — full licence in vendor/novnc/LICENSE.txt)"},
    {"component": "SQLite", "license": "Public Domain", "url": "https://sqlite.org", "use": "Embedded database"},
    {"component": "Python", "license": "PSF-2.0", "url": "https://www.python.org", "use": "Runtime"},
    {"component": "Android Open Source Project (WebView)", "license": "Apache-2.0", "url": "https://source.android.com", "use": "Tablet app shell"},
    {"component": "PyInstaller", "license": "GPL-2.0 with bootloader exception", "url": "https://pyinstaller.org", "use": "Windows app packaging (bootloader exception permits distribution)"},
]


def copyright_line() -> str:
    name = DEVELOPER_NAME if DEVELOPER_NAME.endswith(".") else DEVELOPER_NAME + "."
    return f"© {COPYRIGHT_YEAR} {name} All rights reserved."


def about_payload() -> dict:
    return {
        "app": APP_NAME,
        "tagline": APP_TAGLINE,
        "version": VERSION,
        "developer": {
            "name": DEVELOPER_NAME,
            "email": DEVELOPER_EMAIL,
            "github": DEVELOPER_GITHUB,
            "github_url": f"https://github.com/{DEVELOPER_GITHUB}",
        },
        "copyright": copyright_line(),
        "copyright_year": COPYRIGHT_YEAR,
        "license": LICENSE_NAME,
        "legal": list(LEGAL_LINES),
        "licenses": [dict(x) for x in OPEN_SOURCE],
    }


def _wrap(text: str, width: int) -> list[str]:
    lines: list[str] = []
    cur = ""
    for word in text.split():
        if not cur:
            cur = word
        elif len(cur) + 1 + len(word) <= width:
            cur += " " + word
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    return lines or [""]


def about_text() -> str:
    """Plain-text About block (CLI --about, docs)."""
    d = about_payload()
    inner = 48

    def row(content: str = "") -> str:
        return "│" + content.center(inner)[:inner] + "│"

    def left(content: str = "") -> str:
        return "│ " + content.ljust(inner - 2)[: inner - 2] + " │"

    lines = [
        "┌" + "─" * inner + "┐",
        row(),
        row(d["tagline"]),
        row(f"Version {d['version']}"),
        row(),
        row(f"Developed by {d['developer']['name']}"),
        row(f"Email:  {d['developer']['email']}"),
        row(f"GitHub: github.com/{d['developer']['github']}"),
        row(),
        row("── Legal ──"),
        row(d["copyright"]),
    ]
    for para in d["legal"]:
        for ln in _wrap(para, inner - 2):
            lines.append(left(ln))
    lines.append("└" + "─" * inner + "┘")
    return "\n".join(lines)
