# CafePOS — Third-party components and licenses

CafePOS itself is proprietary software © 2027 Floro Compe Jr. — see [LICENSE](LICENSE).
It is built with the following open-source components. Each remains under its own
license; the licenses below apply only to those components.

| Component | License | Used for | Link |
|---|---|---|---|
| FastAPI | MIT | HTTP API framework | https://fastapi.tiangolo.com |
| Starlette | BSD-3-Clause | Web framework / WebSockets | https://www.starlette.io |
| Uvicorn | BSD-3-Clause | ASGI server (with its standard extras: httptools, uvloop, watchfiles, websockets, python-dotenv, PyYAML, colorama — MIT/BSD/Apache-2.0) | https://www.uvicorn.org |
| Pydantic | MIT | Data validation | https://docs.pydantic.dev |
| websockets | BSD-3-Clause | WebSocket protocol | https://websockets.readthedocs.io |
| noVNC (bundled in `server/static/vendor/novnc` and inside the APK) | **MPL-2.0** | Browser VNC client for the remote screen page (`/vnc`) | https://github.com/novnc/noVNC |
| SQLite | Public Domain | Embedded database | https://sqlite.org |
| Python | PSF-2.0 | Runtime | https://www.python.org |
| Android Open Source Project — WebView | Apache-2.0 | Shell for the tablet app | https://source.android.com |
| PyInstaller | GPL-2.0 with bootloader exception | Packaging the Windows app (the bootloader exception permits distributing the built app under any license) | https://pyinstaller.org |

## noVNC (Mozilla Public License 2.0)

CafePOS bundles unmodified noVNC files under `server/static/vendor/novnc/` (and the
same files are copied into the Android app assets and the Windows package).
The full license text, copyright notices and source are kept alongside the files
in `server/static/vendor/novnc/LICENSE.txt`, `AUTHORS` and the upstream source at
https://github.com/novnc/noVNC. Under MPL-2.0 you may obtain, modify and
redistribute those noVNC files under the terms of that license.

## MIT / BSD / Apache-2.0 components

These components are used as unmodified libraries/tools through their normal
package distributions. Their full license texts are included in the installed
Python packages (`.dist-info/licenses/`) and in the upstream repositories linked
above; they are not vendored into CafePOS's own source tree.

## Icons and fonts

The app uses emoji glyphs rendered by the operating system and no bundled font
files. Application icons are original artwork generated for CafePOS.
