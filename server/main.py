"""CafePOS HTTP + WebSocket API (FastAPI)."""
from __future__ import annotations

import asyncio
import json
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Body, Depends, FastAPI, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from .config import APP_NAME, PROTOCOL_VERSION, VERSION, RuntimeConfig
from .db import Database, audit
from .discovery import DiscoveryResponder, local_ipv4_addresses, primary_ipv4
from .errors import ApiError, forbidden, unauthorized
from .realtime import Hub
from .services import auth as auth_svc
from .services import menu as menu_svc
from .services import orders as orders_svc
from .services import printing as printing_svc
from .services import reports as reports_svc
from .services import settings as settings_svc
from .services import tables as tables_svc
from .services.auth import Ctx
from .services.seed import seed_demo
from .services.state import get_snapshot, snapshot
from .util import now_str

LOCAL_HOSTS = ("127.0.0.1", "::1", "::ffff:127.0.0.1", "localhost", "testclient")


# ---------------------------------------------------------------------------
# App factory
# ---------------------------------------------------------------------------
def create_app(cfg: RuntimeConfig | None = None) -> FastAPI:
    cfg = cfg or RuntimeConfig()
    cfg.data_dir = Path(cfg.data_dir)
    db = Database(cfg.db_path)
    db.init()
    if cfg.seed_demo:
        seed_demo(db)

    hub = Hub()

    async def _heartbeat(app: FastAPI):
        while True:
            await asyncio.sleep(20)
            await app.state.hub.broadcast({"type": "ping", "t": now_str()})

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        tasks = [asyncio.create_task(_heartbeat(app))]
        responder = None
        if app.state.cfg.discovery_enabled:
            responder = DiscoveryResponder(
                app.state.cfg.discovery_port,
                app.state.cfg.port,
                lambda: _shop_name(app.state.db),
            )
            responder.start()
            app.state.discovery = responder
        try:
            yield
        finally:
            if responder is not None:
                responder.stop()
            for t in tasks:
                t.cancel()
            with db.tx() as conn:
                conn.execute("DELETE FROM action_log WHERE created_at < datetime('now', 'localtime', '-7 days')")

    app = FastAPI(title=APP_NAME, version=VERSION, lifespan=lifespan)
    app.state.cfg = cfg
    app.state.db = db
    app.state.hub = hub
    app.state.discovery = None

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["Content-Disposition"],
    )

    # ----------------------------------------------------------- error handlers
    @app.exception_handler(ApiError)
    async def _api_error(_request: Request, exc: ApiError):
        return JSONResponse(status_code=exc.status, content=exc.to_dict())

    @app.exception_handler(sqlite3.IntegrityError)
    async def _integrity_error(_request: Request, exc: sqlite3.IntegrityError):
        return JSONResponse(status_code=409, content={"error": "integrity_error", "message": str(exc)})

    # ------------------------------------------------------------- dependencies
    def get_ctx(request: Request) -> Ctx:
        device_token = request.headers.get("x-device-token") or request.query_params.get("device_token")
        staff_token = request.headers.get("x-staff-token") or request.query_params.get("staff_token")
        auth_header = request.headers.get("authorization", "")
        if not staff_token and auth_header.lower().startswith("bearer "):
            staff_token = auth_header[7:].strip()
        ip = request.client.host if request.client else ""
        return auth_svc.resolve_ctx(db, device_token, staff_token, ip)

    def authed(ctx: Ctx = Depends(get_ctx)) -> Ctx:
        if not (ctx.device or ctx.staff):
            raise unauthorized("Sign in to continue")
        return ctx

    def is_local(request: Request) -> bool:
        if cfg.testing:
            return True
        host = request.client.host if request.client else ""
        return host in LOCAL_HOSTS

    # ------------------------------------------------------------ helpers
    async def broadcast(reason: str, print_jobs: bool = False) -> None:
        with db.tx() as conn:
            Database.bump_state_rev(conn)
        snap = get_snapshot(db)
        await hub.broadcast({"type": "state", "rev": snap["rev"], "reason": reason, "snapshot": snap})
        if print_jobs:
            with db.read() as conn:
                rows = conn.execute(
                    "SELECT id, kind, station, order_id, ticket_id, created_at, created_by "
                    "FROM print_jobs WHERE status='pending' ORDER BY id"
                ).fetchall()
            await hub.broadcast({"type": "print_jobs", "jobs": [dict(r) for r in rows]})

    def run_action(ctx: Ctx, action_id, action_type: str, fn):
        """Execute ``fn`` once per ``action_id`` (idempotent replay after reconnect)."""
        key = str(action_id).strip()[:80] if action_id is not None else ""
        key = key or None
        if key:
            with db.read() as conn:
                row = conn.execute("SELECT response_json FROM action_log WHERE action_id=?", (key,)).fetchone()
            if row:
                data = json.loads(row["response_json"])
                if isinstance(data, dict):
                    data = {**data, "_replayed": True}
                return data
        result = fn()
        if key:
            with db.tx() as conn:
                conn.execute(
                    "INSERT OR IGNORE INTO action_log(action_id, device_id, type, response_json, created_at) VALUES (?,?,?,?,?)",
                    (key, ctx.device["id"] if ctx.device else None, action_type, json.dumps(result, ensure_ascii=False), now_str()),
                )
        return result

    def can_kds(ctx: Ctx) -> bool:
        if ctx.can("kds"):
            return True
        return bool(ctx.device and ctx.device["kind"] == "kds")

    # ======================================================================
    # Public endpoints
    # ======================================================================
    @app.get("/api/health")
    async def health(request: Request):
        return {
            "ok": True,
            "app": APP_NAME,
            "version": VERSION,
            "protocol": PROTOCOL_VERSION,
            "shop_name": _shop_name(db),
            "state_rev": _state_rev(),
            "local": is_local(request),
            "connections": hub.count,
        }

    def _state_rev() -> int:
        with db.read() as conn:
            return int(Database.get_setting(conn, "state_rev", "0") or "0")

    @app.get("/api/info")
    async def info(request: Request):
        with db.read() as conn:
            data = auth_svc.server_info(conn)
        return {
            **data,
            "lan_urls": [f"http://{ip}:{cfg.port}" for ip in local_ipv4_addresses()],
            "local": is_local(request),
            "discovery_port": cfg.discovery_port,
        }

    @app.get("/api/auth/directory")
    async def auth_directory():
        with db.read() as conn:
            rows = conn.execute("SELECT id, name, role, is_active FROM staff WHERE is_active=1 ORDER BY id").fetchall()
        return {"staff": [auth_svc.public_staff(r) for r in rows]}

    @app.post("/api/auth/login")
    async def login(payload: dict = Body(...)):
        device_id = payload.get("device_id")
        try:
            device_id = int(device_id) if device_id is not None else None
        except (TypeError, ValueError):
            device_id = None
        return auth_svc.login(db, str(payload.get("pin", "")), device_id=device_id)

    @app.post("/api/auth/logout")
    async def logout(request: Request, ctx: Ctx = Depends(get_ctx)):
        token = request.headers.get("x-staff-token") or ""
        auth_header = request.headers.get("authorization", "")
        if not token and auth_header.lower().startswith("bearer "):
            token = auth_header[7:].strip()
        auth_svc.logout(db, token or None)
        return {"ok": True}

    @app.get("/api/auth/me")
    async def me(ctx: Ctx = Depends(authed)):
        return {
            "staff": ctx.staff,
            "device": auth_svc._device_public(ctx.device) if ctx.device else None,
            "permissions": sorted(auth_svc.ROLE_PERMS.get(ctx.role, set())) if ctx.staff else [],
            "can_kds": can_kds(ctx),
        }

    # ---------------------------------------------------------- local main POS
    @app.post("/api/devices/local")
    async def local_device(request: Request):
        if not is_local(request):
            raise forbidden("The main POS device token is only issued on the host computer", "not_local")
        ip = request.client.host if request.client else ""
        device = auth_svc.local_device_token(db, ip)
        with db.read() as conn:
            server = auth_svc.server_info(conn)
        return {"device": device, "device_token": device["token"], "server": server, "local": True}

    # ------------------------------------------------------------ device pairing
    @app.post("/api/devices/pair")
    async def pair(payload: dict = Body(...), request: Request = None):
        ip = request.client.host if request and request.client else ""
        return auth_svc.pair_device(
            db,
            code=str(payload.get("code", "")),
            name=payload.get("name"),
            model=str(payload.get("model", "")),
            app_version=str(payload.get("app_version", "")),
            ip=ip,
        )

    @app.post("/api/devices/heartbeat")
    async def device_heartbeat(ctx: Ctx = Depends(authed)):
        return {"ok": True, "server_time": now_str(), "rev": _state_rev()}

    # ======================================================================
    # Live state
    # ======================================================================
    @app.get("/api/state")
    async def state(ctx: Ctx = Depends(authed)):
        return get_snapshot(db)

    @app.websocket("/ws")
    async def websocket_endpoint(ws: WebSocket):
        device_token = ws.query_params.get("device_token") or ws.headers.get("x-device-token")
        staff_token = ws.query_params.get("staff_token") or ws.headers.get("x-staff-token")
        ip = ws.client.host if ws.client else ""
        ctx = auth_svc.resolve_ctx(db, device_token, staff_token, ip)
        if not (ctx.device or ctx.staff):
            await ws.close(code=4401)
            return
        meta = {
            "device_id": ctx.device["id"] if ctx.device else None,
            "device": ctx.device["name"] if ctx.device else "",
            "staff": ctx.staff["name"] if ctx.staff else "",
            "label": (ctx.device["name"] if ctx.device else "browser") + (f" / {ctx.staff['name']}" if ctx.staff else ""),
        }
        await hub.connect(ws, meta)
        try:
            snap = get_snapshot(db)
            with db.read() as conn:
                sinfo = auth_svc.server_info(conn)
            await ws.send_json({"type": "hello", "server": sinfo, "snapshot": snap, "you": meta})
            while True:
                raw = await ws.receive_text()
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(msg, dict) and msg.get("type") == "ping":
                    await ws.send_json({"type": "pong", "t": now_str(), "rev": _state_rev()})
        except WebSocketDisconnect:
            pass
        except Exception:  # noqa: BLE001 - connection dropped while sending
            pass
        finally:
            hub.disconnect(ws)

    # ======================================================================
    # Orders
    # ======================================================================
    @app.post("/api/orders")
    async def create_order(payload: dict = Body(...), ctx: Ctx = Depends(authed)):
        ctx.require("order")
        result = run_action(ctx, payload.get("action_id"), "order.create", lambda: orders_svc.create_order(db, ctx, payload))
        await broadcast("order.created")
        return result

    @app.get("/api/orders/{order_id}")
    async def get_order(order_id: int, ctx: Ctx = Depends(authed)):
        return orders_svc.get_order(db, order_id)

    @app.post("/api/orders/{order_id}/items")
    async def add_items(order_id: int, payload: dict = Body(...), ctx: Ctx = Depends(authed)):
        ctx.require("order")
        result = run_action(ctx, payload.get("action_id"), "order.add_items", lambda: orders_svc.add_items(
            db, ctx, order_id, payload.get("items") or [], payload.get("order_rev")))
        await broadcast("order.items_added")
        return result

    @app.patch("/api/orders/{order_id}/items/{item_id}")
    async def update_item(order_id: int, item_id: int, payload: dict = Body(...), ctx: Ctx = Depends(authed)):
        ctx.require("order")
        result = run_action(ctx, payload.get("action_id"), "order.update_item", lambda: orders_svc.update_item(
            db, ctx, order_id, item_id, payload, payload.get("order_rev")))
        await broadcast("order.item_updated")
        return result

    @app.delete("/api/orders/{order_id}/items/{item_id}")
    async def remove_item(order_id: int, item_id: int, order_rev: int | None = Query(default=None), action_id: str | None = Query(default=None), ctx: Ctx = Depends(authed)):
        ctx.require("order")
        result = run_action(ctx, action_id, "order.remove_item", lambda: orders_svc.remove_item(
            db, ctx, order_id, item_id, order_rev))
        await broadcast("order.item_removed")
        return result

    @app.post("/api/orders/{order_id}/items/{item_id}/void")
    async def void_item(order_id: int, item_id: int, payload: dict = Body(...), ctx: Ctx = Depends(authed)):
        ctx.require("order")
        result = run_action(ctx, payload.get("action_id"), "order.void_item", lambda: orders_svc.void_item(
            db, ctx, order_id, item_id, str(payload.get("kind", "void")), payload.get("reason", ""),
            manager_pin=payload.get("manager_pin"), order_rev=payload.get("order_rev")))
        await broadcast("order.item_voided")
        return result

    @app.post("/api/orders/{order_id}/items/{item_id}/status")
    async def item_status(order_id: int, item_id: int, payload: dict = Body(...), ctx: Ctx = Depends(authed)):
        if not can_kds(ctx):
            raise forbidden("Your role cannot update kitchen/bar item status", "forbidden")
        result = orders_svc.set_item_status(db, ctx, item_id, str(payload.get("status", "")), order_id=order_id)
        await broadcast("order.item_status")
        return result

    @app.post("/api/orders/{order_id}/fire")
    async def fire(order_id: int, payload: dict = Body(default={}), ctx: Ctx = Depends(authed)):
        ctx.require("order")
        result = run_action(ctx, payload.get("action_id"), "order.fire", lambda: orders_svc.fire_items(
            db, ctx, order_id, stations=payload.get("stations"), course=payload.get("course"),
            item_ids=payload.get("item_ids"), order_rev=payload.get("order_rev")))
        await broadcast("order.fired", print_jobs=True)
        return result

    @app.post("/api/orders/{order_id}/bill")
    async def request_bill(order_id: int, payload: dict = Body(default={}), ctx: Ctx = Depends(authed)):
        ctx.require("order")
        result = run_action(ctx, payload.get("action_id"), "order.bill", lambda: orders_svc.request_bill(db, ctx, order_id))
        await broadcast("order.bill_requested", print_jobs=True)
        return result

    @app.post("/api/orders/{order_id}/discount")
    async def discount(order_id: int, payload: dict = Body(...), ctx: Ctx = Depends(authed)):
        ctx.require("discount")
        result = orders_svc.apply_discount(db, ctx, order_id, payload)
        await broadcast("order.discount")
        return result

    @app.post("/api/orders/{order_id}/transfer")
    async def transfer(order_id: int, payload: dict = Body(...), ctx: Ctx = Depends(authed)):
        ctx.require("order")
        result = run_action(ctx, payload.get("action_id"), "order.transfer", lambda: orders_svc.transfer_order(
            db, ctx, order_id, int(payload.get("table_id", 0)), payload.get("order_rev")))
        await broadcast("order.transferred")
        return result

    @app.post("/api/orders/{order_id}/merge")
    async def merge(order_id: int, payload: dict = Body(...), ctx: Ctx = Depends(authed)):
        ctx.require("order")
        result = run_action(ctx, payload.get("action_id"), "order.merge", lambda: orders_svc.merge_orders(
            db, ctx, order_id, int(payload.get("target_order_id", 0)),
            source_rev=payload.get("order_rev"), target_rev=payload.get("target_rev")))
        await broadcast("order.merged")
        return result

    @app.post("/api/orders/{order_id}/split")
    async def split(order_id: int, payload: dict = Body(...), ctx: Ctx = Depends(authed)):
        ctx.require("order")
        result = run_action(ctx, payload.get("action_id"), "order.split", lambda: orders_svc.split_order(
            db, ctx, order_id, item_ids=payload.get("item_ids"), seats=payload.get("seats"),
            target_table_id=payload.get("target_table_id"), order_rev=payload.get("order_rev")))
        await broadcast("order.split")
        return result

    @app.post("/api/orders/{order_id}/meta")
    async def meta(order_id: int, payload: dict = Body(...), ctx: Ctx = Depends(authed)):
        ctx.require("order")
        result = orders_svc.update_order_meta(db, ctx, order_id, payload)
        await broadcast("order.updated")
        return result

    @app.post("/api/orders/{order_id}/void")
    async def void_order(order_id: int, payload: dict = Body(...), ctx: Ctx = Depends(authed)):
        ctx.require("order")
        result = run_action(ctx, payload.get("action_id"), "order.void", lambda: orders_svc.void_order(
            db, ctx, order_id, payload.get("reason", ""), manager_pin=payload.get("manager_pin")))
        await broadcast("order.voided")
        return result

    @app.post("/api/orders/{order_id}/payments")
    async def add_payment(order_id: int, payload: dict = Body(...), ctx: Ctx = Depends(authed)):
        ctx.require("checkout")
        result = run_action(ctx, payload.get("action_id"), "order.payment", lambda: orders_svc.add_payment(
            db, ctx, order_id, payload, payload.get("order_rev")))
        await broadcast("order.payment")
        return result

    @app.post("/api/orders/{order_id}/checkout")
    async def checkout(order_id: int, payload: dict = Body(default={}), ctx: Ctx = Depends(authed)):
        ctx.require("checkout")
        result = run_action(ctx, payload.get("action_id"), "order.checkout", lambda: orders_svc.checkout(
            db, ctx, order_id, payload.get("payments") or [], order_rev=payload.get("order_rev"),
            print_receipt=bool(payload.get("print_receipt", True)), note=payload.get("note")))
        await broadcast("order.closed", print_jobs=True)
        return result

    @app.get("/api/orders/{order_id}/receipt")
    async def receipt(order_id: int, ctx: Ctx = Depends(authed)):
        return orders_svc.get_closed_order(db, order_id)

    # ---------------------------------------------------------------- KDS
    @app.post("/api/tickets/{ticket_id}/status")
    async def ticket_status(ticket_id: int, payload: dict = Body(...), ctx: Ctx = Depends(authed)):
        if not can_kds(ctx):
            raise forbidden("Your role cannot update kitchen/bar tickets", "forbidden")
        result = orders_svc.set_ticket_status(db, ctx, ticket_id, str(payload.get("status", "")))
        await broadcast("ticket.status")
        return result

    @app.post("/api/tickets/{ticket_id}/reprint")
    async def ticket_reprint(ticket_id: int, ctx: Ctx = Depends(authed)):
        if not can_kds(ctx):
            raise forbidden("Your role cannot reprint tickets", "forbidden")
        result = orders_svc.reprint_ticket(db, ctx, ticket_id)
        await broadcast("ticket.reprinted", print_jobs=True)
        return result

    # ======================================================================
    # Printing
    # ======================================================================
    def _can_print(ctx: Ctx) -> bool:
        return ctx.can("printers") or bool(ctx.device and ctx.device["kind"] == "main_pos")

    @app.get("/api/print/jobs")
    async def print_jobs(status: str | None = Query(default=None), limit: int = Query(default=100), ctx: Ctx = Depends(authed)):
        if not _can_print(ctx):
            raise forbidden("Only the main POS or a manager can view print jobs", "forbidden")
        return {"jobs": printing_svc.list_print_jobs(db, status=status, limit=limit)}

    @app.get("/api/print/jobs/{job_id}")
    async def print_job(job_id: int, ctx: Ctx = Depends(authed)):
        if not _can_print(ctx):
            raise forbidden("Only the main POS or a manager can view print jobs", "forbidden")
        with db.read() as conn:
            row = conn.execute("SELECT * FROM print_jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            raise ApiError(404, "not_found", "Print job not found")
        return dict(row)

    @app.post("/api/print/jobs/{job_id}")
    async def print_job_update(job_id: int, payload: dict = Body(...), ctx: Ctx = Depends(authed)):
        if not _can_print(ctx):
            raise forbidden("Only the main POS or a manager can update print jobs", "forbidden")
        job = printing_svc.update_print_job(db, job_id, str(payload.get("status", "")), str(payload.get("error", "")))
        await broadcast("print.updated")
        return job

    @app.post("/api/print/test")
    async def print_test(payload: dict = Body(...), ctx: Ctx = Depends(authed)):
        if not _can_print(ctx):
            raise forbidden("Only the main POS or a manager can test printers", "forbidden")
        job = printing_svc.test_print(db, ctx, str(payload.get("station", "receipt")))
        await broadcast("print.test", print_jobs=True)
        return job

    # ======================================================================
    # Reports
    # ======================================================================
    @app.get("/api/reports/x")
    async def report_x(date: str | None = Query(default=None), live: bool = Query(default=False), ctx: Ctx = Depends(authed)):
        ctx.require("reports")
        return reports_svc.x_report(db, date, live=live)

    @app.post("/api/reports/z")
    async def report_z_close(payload: dict = Body(default={}), ctx: Ctx = Depends(authed)):
        ctx.require("reports")
        data = reports_svc.close_day_z(db, ctx, payload.get("date"))
        await broadcast("report.z")
        return data

    @app.get("/api/reports/z")
    async def report_z(date: str | None = Query(default=None), ctx: Ctx = Depends(authed)):
        ctx.require("reports")
        return reports_svc.get_z(db, date)

    @app.get("/api/reports/daily")
    async def report_daily(date_from: str | None = Query(default=None, alias="from"), date_to: str | None = Query(default=None, alias="to"), ctx: Ctx = Depends(authed)):
        ctx.require("reports")
        return {"days": reports_svc.daily_summaries(db, date_from, date_to)}

    @app.get("/api/reports/sales")
    async def report_sales(date: str | None = Query(default=None), ctx: Ctx = Depends(authed)):
        ctx.require("reports")
        return {"date": date, "sales": reports_svc.list_sales(db, date)}

    @app.get("/api/reports/export")
    async def report_export(date: str | None = Query(default=None), format: str = Query(default="json"), type: str = Query(default="z"), ctx: Ctx = Depends(authed)):
        ctx.require("reports")
        filename, media_type, body = reports_svc.export_report(db, date, format, type)
        return Response(content=body, media_type=media_type, headers={"Content-Disposition": f'attachment; filename="{filename}"'})

    @app.get("/api/audit")
    async def audit_list(date: str | None = Query(default=None), action: str | None = Query(default=None), limit: int = Query(default=200), ctx: Ctx = Depends(authed)):
        ctx.require("reports")
        limit = max(1, min(500, limit))
        with db.read() as conn:
            sql = "SELECT * FROM audit_log WHERE 1=1"
            params: list = []
            if date:
                sql += " AND substr(at,1,10)=?"
                params.append(date)
            if action:
                sql += " AND action=?"
                params.append(action)
            sql += " ORDER BY id DESC LIMIT ?"
            params.append(limit)
            rows = conn.execute(sql, params).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["detail"] = json.loads(d.pop("detail_json") or "{}")
            except ValueError:
                d["detail"] = {}
            out.append(d)
        return {"entries": out}

    # ======================================================================
    # Admin: menu
    # ======================================================================
    @app.get("/api/admin/menu")
    async def admin_menu(ctx: Ctx = Depends(authed)):
        ctx.require("menu")
        return menu_svc.menu_admin(db)

    @app.post("/api/admin/categories")
    async def create_category(payload: dict = Body(...), ctx: Ctx = Depends(authed)):
        ctx.require("menu")
        result = menu_svc.create_category(db, ctx, payload)
        await broadcast("menu.updated")
        return result

    @app.patch("/api/admin/categories/{category_id}")
    async def update_category(category_id: int, payload: dict = Body(...), ctx: Ctx = Depends(authed)):
        ctx.require("menu")
        result = menu_svc.update_category(db, ctx, category_id, payload)
        await broadcast("menu.updated")
        return result

    @app.delete("/api/admin/categories/{category_id}")
    async def delete_category(category_id: int, ctx: Ctx = Depends(authed)):
        ctx.require("menu")
        menu_svc.delete_category(db, ctx, category_id)
        await broadcast("menu.updated")
        return {"ok": True}

    @app.post("/api/admin/products")
    async def create_product(payload: dict = Body(...), ctx: Ctx = Depends(authed)):
        ctx.require("menu")
        result = menu_svc.create_product(db, ctx, payload)
        await broadcast("menu.updated")
        return result

    @app.patch("/api/admin/products/{product_id}")
    async def update_product(product_id: int, payload: dict = Body(...), ctx: Ctx = Depends(authed)):
        ctx.require("menu")
        result = menu_svc.update_product(db, ctx, product_id, payload)
        await broadcast("menu.updated")
        return result

    @app.delete("/api/admin/products/{product_id}")
    async def delete_product(product_id: int, ctx: Ctx = Depends(authed)):
        ctx.require("menu")
        menu_svc.delete_product(db, ctx, product_id)
        await broadcast("menu.updated")
        return {"ok": True}

    @app.post("/api/admin/modifier-groups")
    async def create_group(payload: dict = Body(...), ctx: Ctx = Depends(authed)):
        ctx.require("menu")
        result = menu_svc.create_modifier_group(db, ctx, payload)
        await broadcast("menu.updated")
        return result

    @app.patch("/api/admin/modifier-groups/{group_id}")
    async def update_group(group_id: int, payload: dict = Body(...), ctx: Ctx = Depends(authed)):
        ctx.require("menu")
        result = menu_svc.update_modifier_group(db, ctx, group_id, payload)
        await broadcast("menu.updated")
        return result

    @app.delete("/api/admin/modifier-groups/{group_id}")
    async def delete_group(group_id: int, ctx: Ctx = Depends(authed)):
        ctx.require("menu")
        menu_svc.delete_modifier_group(db, ctx, group_id)
        await broadcast("menu.updated")
        return {"ok": True}

    # ======================================================================
    # Admin: tables, staff, devices, settings
    # ======================================================================
    @app.get("/api/admin/tables")
    async def admin_tables(ctx: Ctx = Depends(authed)):
        ctx.require("tables")
        return {"tables": tables_svc.list_tables_admin(db)}

    @app.post("/api/admin/tables")
    async def create_table(payload: dict = Body(...), ctx: Ctx = Depends(authed)):
        ctx.require("tables")
        result = tables_svc.create_table(db, ctx, payload)
        await broadcast("tables.updated")
        return result

    @app.patch("/api/admin/tables/{table_id}")
    async def update_table(table_id: int, payload: dict = Body(...), ctx: Ctx = Depends(authed)):
        ctx.require("tables")
        result = tables_svc.update_table(db, ctx, table_id, payload)
        await broadcast("tables.updated")
        return result

    @app.delete("/api/admin/tables/{table_id}")
    async def delete_table(table_id: int, ctx: Ctx = Depends(authed)):
        ctx.require("tables")
        tables_svc.delete_table(db, ctx, table_id)
        await broadcast("tables.updated")
        return {"ok": True}

    @app.get("/api/admin/staff")
    async def admin_staff(ctx: Ctx = Depends(authed)):
        ctx.require("staff")
        return {"staff": auth_svc.list_staff(db)}

    @app.post("/api/admin/staff")
    async def create_staff(payload: dict = Body(...), ctx: Ctx = Depends(authed)):
        ctx.require("staff")
        result = auth_svc.create_staff(db, ctx, payload.get("name", ""), payload.get("role", ""), str(payload.get("pin", "")))
        await broadcast("staff.updated")
        return result

    @app.patch("/api/admin/staff/{staff_id}")
    async def update_staff(staff_id: int, payload: dict = Body(...), ctx: Ctx = Depends(authed)):
        ctx.require("staff")
        result = auth_svc.update_staff(db, ctx, staff_id, payload)
        await broadcast("staff.updated")
        return result

    @app.delete("/api/admin/staff/{staff_id}")
    async def delete_staff(staff_id: int, ctx: Ctx = Depends(authed)):
        ctx.require("staff")
        auth_svc.delete_staff(db, ctx, staff_id)
        await broadcast("staff.updated")
        return {"ok": True}

    @app.get("/api/devices")
    async def devices_list(ctx: Ctx = Depends(authed)):
        ctx.require("devices")
        online = set()
        for ws, meta in hub._conns.items():  # noqa: SLF001 - read-only inspection
            if meta.get("device_id"):
                online.add(meta["device_id"])
        devices = auth_svc.list_devices(db)
        for d in devices:
            d["online"] = d["id"] in online
        return {"devices": devices, "pending_jobs": _pending_print_count()}

    def _pending_print_count() -> int:
        with db.read() as conn:
            return conn.execute("SELECT COUNT(*) AS n FROM print_jobs WHERE status='pending'").fetchone()["n"]

    @app.post("/api/devices/pairing-code")
    async def devices_pairing_code(payload: dict = Body(default={}), ctx: Ctx = Depends(authed)):
        ctx.require("devices")
        device = auth_svc.create_pairing_code(db, ctx, name=payload.get("name"), kind=str(payload.get("kind") or "tablet"))
        await broadcast("devices.updated")
        return device

    @app.patch("/api/devices/{device_id}")
    async def devices_update(device_id: int, payload: dict = Body(...), ctx: Ctx = Depends(authed)):
        ctx.require("devices")
        device = auth_svc.update_device(db, ctx, device_id, payload)
        if device["revoked"]:
            await hub.close_device(device_id)
        await broadcast("devices.updated")
        return device

    @app.delete("/api/devices/{device_id}")
    async def devices_delete(device_id: int, ctx: Ctx = Depends(authed)):
        ctx.require("devices")
        auth_svc.delete_device(db, ctx, device_id)
        await hub.close_device(device_id)
        await broadcast("devices.updated")
        return {"ok": True}

    @app.get("/api/admin/settings")
    async def admin_settings(ctx: Ctx = Depends(authed)):
        ctx.require("settings")
        return settings_svc.get_settings(db)

    @app.put("/api/admin/settings")
    async def admin_settings_update(payload: dict = Body(...), ctx: Ctx = Depends(authed)):
        ctx.require("settings")
        result = settings_svc.update_settings(db, ctx, payload)
        await broadcast("settings.updated")
        return result

    # ======================================================================
    # Static web app (main POS + tablet + KDS share one UI)
    # ======================================================================
    static_dir = cfg.static_dir
    if static_dir.exists():
        app.mount("/", StaticFiles(directory=str(static_dir), html=True), name="static")

    return app


def _shop_name(db: Database) -> str:
    with db.read() as conn:
        return Database.get_setting(conn, "shop_name", "CafePOS")
