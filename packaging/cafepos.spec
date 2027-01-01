# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for CafePOS (Windows 11, one-folder build).

Build on Windows from the project root:
    pyinstaller --noconfirm --clean packaging\\cafepos.spec
Output:
    dist\\CafePOS\\CafePOS.exe   (+ _internal folder — keep them together)
"""
import os
import sys

project_root = os.path.abspath(os.path.join(SPECPATH, ".."))  # noqa: F821
version_file = os.path.join(SPECPATH, "version_info.txt")  # noqa: F821 (Windows .exe resource)

datas = [
    (os.path.join(project_root, "server", "schema.sql"), "server"),
    (os.path.join(project_root, "server", "static"), os.path.join("server", "static")),
    (os.path.join(project_root, "LICENSE"), "."),
    (os.path.join(project_root, "THIRD_PARTY_LICENSES.md"), "."),
]

hiddenimports = [
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.http.h11_impl",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.protocols.websockets.websockets_impl",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
    "websockets",
    "websockets.asyncio",
    "websockets.asyncio.server",
    "websockets.legacy",
    "websockets.legacy.server",
    "fastapi",
    "starlette",
]

excludes = ["tkinter", "unittest", "pytest", "_pytest", "pydoc", "doctest", "numpy", "pandas", "PIL"]

a = Analysis(
    [os.path.join(project_root, "run.py")],
    pathex=[project_root],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="CafePOS",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,  # keep the console: it shows the LAN URLs + serves as a simple log window
    disable_windowed_traceback=False,
    version=version_file if sys.platform == "win32" and os.path.exists(version_file) else None,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="CafePOS",
)
