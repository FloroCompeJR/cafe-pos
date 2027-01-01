# CafePOS — System Architecture & LAN Sync Protocol

## 1. Why this stack

| Layer | Choice | Why it fits a LAN café POS |
|---|---|---|
| Main POS host | **Python 3.11+ / FastAPI + Uvicorn**, single process | One tiny runtime on the Windows PC. FastAPI gives typed JSON routes, async WebSockets and static hosting in one dependency-light package; PyInstaller turns it into `CafePOS.exe`. Python is also easy to extend later (same language as the existing Comp's POS toolbox). |
| Database | **SQLite in WAL mode** (`cafepos.db`) | Zero-install, single file, easy backup. WAL lets readers proceed while the single writer commits. All writes go through one process lock + `BEGIN IMMEDIATE`, so the bookkeeping stays consistent without a database server. |
| Main POS & tablet UI | **One responsive web app** (vanilla JS + CSS, no build step) served by the host and bundled in the APK | Same screens on the Windows main POS, tablet browsers and the Android app; fixes ship in one place. No bundler/toolchain to maintain; loads instantly from LAN or local assets. |
| Android client | **Native WebView shell** (`MainActivity.java`, no AndroidX) + bundled assets | APK is < 1 MB, sideload-friendly and opens offline. The only native code is the UDP broadcast discovery bridge (`window.CafeNative.discover()`), which a browser cannot do. Works from Android 8+ and avoids Play Services / cloud dependencies. |
| Realtime | **WebSocket push of a full state snapshot** | A café has tens of tables and a ~30-item menu; a snapshot is ~15–25 KB. Full-snapshot push removes merge bugs (every device converges to the exact same view) and makes reconnect logic trivial. |
| Discovery | **UDP broadcast request/response** on 47800 | Works on every Wi-Fi router and Android device, no mDNS daemon or extra app permissions. Manual IP entry is the fallback if a router blocks broadcast. |
| Printing | **ESC/POS raw** over TCP 9100 or Windows spooler; browser print fallback | Covers Wi-Fi/Ethernet thermal printers, USB printers shared as a Windows queue, and PDF/any-printer fallback via the browser print dialog. |

> Alternatives considered: Node.js/Fastify (equally fine, but doubles runtimes when extending the Python Comp's POS ecosystem); Flutter/Capacitor clients (larger toolchain and APK; not needed because the UI is a responsive web app); mDNS (Bonjour/Zeroconf adds platform dependencies on Windows).

## 2. Components

```
                        SHOP WI-FI / LAN (no internet needed)
   ┌──────────────────────────────┐          ┌──────────────────────────────┐
   │  Tablet-1 (Android WebView)  │          │  Tablet-2 (Android WebView)  │
   │  assets/www (same UI)        │          │  or browser / KDS display    │
   │  localStorage: conn, session │          │                              │
   │  offline queue (action_id)   │          │                              │
   └───────┬───────────────▲──────┘          └───────┬───────────────▲──────┘
     HTTP  │ REST + WS     │ state push        HTTP  │ REST + WS     │ state push
           ▼               │                         ▼               │
   ┌─────────────────────────────────────────────────────────────────────────┐
   │  WINDOWS PC — CafePOS.exe  (FastAPI + Uvicorn, 0.0.0.0:8090)            │
   │                                                                         │
   │  REST /api/* ──► services (auth, orders, checkout, printing, reports…)  │
   │  WS /ws ────────► Hub.broadcast({type:"state", snapshot, rev})          │
   │  UDP :47800 ────► DiscoveryResponder (name, host, port, version)        │
   │  Print agent ───► ESC/POS over TCP 9100 | Windows spooler | browser UI │
   │                         │                                               │
   │                   SQLite WAL  data/cafepos.db                           │
   └─────────────────────────────────────────────────────────────────────────┘
             │                                    │
      Main POS browser window              Receipt / Bar / Kitchen printers
      (same web app, ?mode=pos)            (network, USB queue, or browser PDF)
```

**Devices & identities**

- **Device token** (header `X-Device-Token`): issued once at pairing (or auto-issued to the host PC via `POST /api/devices/local`, which only answers localhost). Identifies a tablet / KDS / main POS. Revocable.
- **Staff session** (header `X-Staff-Token`): short-lived (12 h) token from PIN login. Carries role → permissions.
- Every mutation requires a staff session with the right permission (e.g. `checkout`). A KDS device may update tickets without a staff session when paired with kind `kds`. The main POS device alone may read/ack print jobs.

**Permissions**

| Permission | admin | manager | cashier | server | barista |
|---|:-:|:-:|:-:|:-:|:-:|
| `order` (open tables, add/fire items, transfer/merge/split, bill, void request) | ✅ | ✅ | ✅ | ✅ | – |
| `void_approve` (approve without PIN) | ✅ | ✅ | – | – | – |
| `discount` | ✅ | ✅ | ✅ | – | – |
| `checkout` (payments, close bill) | ✅ | ✅ | ✅ | – | – |
| `kds` (ready/served, reprint) | ✅ | ✅ | ✅ | ✅ | ✅ |
| `reports`, `menu`, `tables`, `staff`, `devices`, `settings`, `printers` | ✅ | ✅ | – | – | – |

Voids, comps and whole-bill voids always need a manager/admin **session or PIN** (`verify_manager_pin`); the approving manager and the actor are written to `audit_log`.

## 3. LAN discovery protocol (UDP 47800)

1. Client broadcasts a small JSON datagram to port **47800** (255.255.255.255 and each interface's broadcast address):
   ```json
   {"cafepos":"discover","v":1}
   ```
2. Any CafePOS host on the LAN answers **unicast** to the sender:
   ```json
   {"cafepos":"server","name":"Brew & Bean Cafe","host":"192.168.1.20",
    "hosts":["192.168.1.20"],"port":8090,"version":"1.0.0","protocol":1}
   ```
3. The tablet lists each responder (deduplicated by source IP + port). The source address of the reply is used as the reachable host. Tapping a result opens the pairing step (`POST /api/devices/pair`).
4. If the router blocks broadcasts (AP isolation, guest Wi-Fi), the tablet falls back to typing `http://<pc-ip>:8090` (the server prints its LAN URLs on startup; they are also visible in `/api/info`).

The responder runs in a daemon thread; the server itself only needs **TCP 8090** and **UDP 47800** inbound on the Private firewall profile.

## 4. Pairing flow

```
Main POS (admin)                           Tablet
POST /api/devices/pairing-code  ──────►  shows code e.g. "482913" (10 min, one-time)
                                           POST /api/devices/pair {code, name, model, app_version}
                                           ◄── {device_token, device{name, kind}, server}
                                           saves conn {baseUrl, deviceToken, name} in localStorage
                                           POST /api/auth/login {pin, device_id} → staff_token
```

- Codes are single-use and expire after 10 minutes; redeeming a name that is already paired returns `409 device_name_taken`.
- Revoking a device rotates its token, clears its staff sessions and closes its WebSockets immediately (close code 4403).
- A pairing code can target a pre-named device (`Tablet-1`) or auto-name the next free `Tablet-N`. Kind is `tablet` (order taking) or `kds` (display).

## 5. Realtime sync (WebSocket `/ws`)

Connect: `ws://<host>:8090/ws?device_token=…&staff_token=…` (either token alone is enough to connect; mutations still need staff rights per endpoint).

| Direction | Message | Meaning |
|---|---|---|
| server → client | `{"type":"hello","server":{…},"snapshot":{…},"you":{…}}` | Sent once on connect. Snapshot is the full current state (below). |
| server → client | `{"type":"state","rev":N,"reason":"order.fired","snapshot":{…}}` | Broadcast after **every successful mutation**. `rev` is a global monotonically increasing counter (also persisted as `settings.state_rev`). |
| server → client | `{"type":"print_jobs","jobs":[{id,kind,station,order_id,ticket_id,created_at,created_by}]}` | Broadcast after mutations that may create print jobs; tells the main POS to refresh its pending print queue. |
| server → client | `{"type":"ping"}` (every 20 s) | Heartbeat. |
| client → server | `{"type":"ping"}` → `{"type":"pong", …}` | Optional client heartbeat. |

**Snapshot shape**

```jsonc
{
  "rev": 128, "server_time": "2027-01-01 19:42:10", "business_date": "2027-01-01",
  "settings": { "shop_name": "…", "tax_mode": "inclusive", "tax_rate": 12, "service_charge_rate": 0,
                "currency": "₱", "printers": { "receipt": {…}, "bar": {…}, "kitchen": {…} } },
  "staff":    [ {"id": 1, "name": "Admin", "role": "admin"} ],          // never PINs/hashes
  "categories": [ {"id": 1, "name": "Espresso", "station": "bar"} ],
  "products":   [ {"id": 3, "name": "Latte", "price_centavos": 16000, "station": "bar",
                   "category_id": 1, "modifier_group_ids": [1,2,3,4,5,7]} ],
  "modifier_groups": [ {"id": 1, "name": "Size", "selection_type": "single", "is_required": true,
                        "max_select": 1, "modifiers": [ {"id": 1, "name": "Small (12oz)", "price_delta_centavos": 0} ]} ],
  "tables":  [ {"id": 3, "name": "T3", "zone": "Indoor", "seats": 4, "state": "occupied",
                "order_id": 12, "order_no": "20270101-004", "guests": 2, "total_centavos": 89000,
                "item_count": 3, "pending_count": 0, "opened_at": "…", "server_name": "Cashier", "rev": 7} ],
  "orders":  [ /* every open / bill_requested bill: full order + items (with modifiers, status, void info) + payments */ ],
  "tickets": [ /* KDS feed derived from live fired/ready items grouped by ticket: station, ticket_no, state new|partial|ready */ ]
}
```

Closed, voided and merged bills leave the snapshot and are available via `/api/orders/{id}/receipt`, `/api/reports/*`.

## 6. Actions, idempotency & conflict policy

All mutations are ordinary REST calls with a JSON body. Mutating calls from the web client include `action_id` (UUID) in the body (or `?action_id=` for DELETE).

### Idempotent replay

The server stores the JSON response of every successful action in `action_log(action_id PRIMARY KEY, …)` for 7 days.
If the same `action_id` arrives again (e.g. a tablet re-sends a queued action after a flaky reconnect), the stored response is returned with `"_replayed": true` — **no double add, no double payment, no duplicate receipt**.

Failed requests (4xx/5xx) are **not** recorded, so a corrected retry can reuse or replace the action.

### Optimistic locking (`order_rev`)

Each bill has `orders.rev`, incremented on every change to the bill, its items, discount or payments. State-changing actions accept `order_rev` (the value the client last saw):

| Action | Stale `order_rev` behaviour |
|---|---|
| `POST /orders/{id}/items` (add) | **Merges safely.** Items are appended; response includes `warning: {code:"order_changed", …}` with the new rev so the tablet can refresh. |
| `PATCH/DELETE item`, `fire`, `void/comp`, `transfer`, `merge`, `split`, `payments`, `checkout` | `409 {"error":"conflict","current_rev":N,"order":{…current bill…}}` — nothing is written. |
| `POST /orders` on an occupied table | `409 {"error":"table_in_use","order":{…existing bill…}}` |
| Split/merge/payment with recorded payments | `409 has_payments` / `table_in_use` etc. |

The WebSocket snapshot pushes the latest state to all devices anyway, so a conflict dialog simply reflects truth that is already on screen.

### Offline queue on clients (tablets)

```
offline (window 'offline' or WS closed) ─► state.online = false, banner + queue badge
mutate(…, queueable=true)  ──► localStorage "cafepos.queue": [{action_id, method, path, body, label, ts}]
reconnect (WS hello)       ──► replay in FIFO order with the same action_id
   2xx              → remove from queue (idempotent even if it had actually been applied before the drop)
   401              → refresh staff session
   network error    → stop; keep remaining items for the next reconnect
   409/4xx/5xx      → drop item + collect {label, message} → "Sync conflicts" dialog + refreshed UI
```

Queueable actions: add/edit/remove pending item, fire, item/ticket status, bill request, discount, void/comp (PIN checked at replay).
Not queueable (must be online): opening a table/takeaway, transfer/merge/split, payments/checkout, admin changes, printer actions. Checkout on stale data is the one thing a POS must never do.

### Cutoff of offline support

- Tablet app assets are local (`file:///android_asset/www`), so the app opens and shows the cached snapshot (`cafepos.snapshot`) even when the server is off.
- Browser-served clients require the server to load the page initially (cached by the browser after that).

## 7. Bill arithmetic (single source of truth: `services/orders.compute_totals`)

All money is **integer centavos**. `round_half_up` is used everywhere.

```
subtotal   = Σ line_total_centavos of non-voided items        (comped items contribute 0)
discount   = percent ? round_half_up(subtotal × pct / 100) : min(amount, subtotal)
base       = subtotal − discount
service    = round_half_up(base × service_rate / 100)
inclusive  = round_half_up((base + service) × tax_rate / (100 + tax_rate));  total = base + service
exclusive  = round_half_up((base + service) × tax_rate / 100);               total = base + service + tax
none       = 0;                                                               total = base + service
paid       = Σ payments.amount_centavos        change = Σ payments.change_centavos
```

- Item unit price = product base price + Σ selected modifier deltas (validated against required groups and max selections).
- Rates are copied onto the bill (`tax_rate`, `service_rate`, `tax_mode`) at creation, so later settings changes never alter open bills.
- Cash payments: `amount` = applied to the bill, `tendered` ≥ amount, `change = tendered − amount`.
- Checkout requires new + existing payments to cover **exactly** the remaining balance (change is handled through tendered); zero-total bills (100% discount/comp) close with no payments.

## 8. Tickets & KDS

- Firing pending items creates one ticket per station (`bar` / `kitchen`) with a daily number (`#001`, `#002`…), renders the ticket text snapshot and queues a print job.
- KDS tickets are **derived from live items** (`order_items.ticket_id` where status is `fired` or `ready`), not from a frozen ticket copy. That is why transfer, merge, split and item voids stay correct on the display:
  - per item: `pending → fired → ready → served`; `void` removes it from the KDS; `comp` keeps it visible (marked COMP) at zero price.
  - a ticket's state = `new` (all fired), `partial` (some ready), `ready` (all ready); tickets disappear when all items are served/voided or the bill closes.
- Reprint always re-sends the ticket's stored text.

## 9. Printing pipeline

```
mutation (fire / request bill / checkout / reprint / test)
   └─ create_print_job(conn, …)  → INSERT print_jobs(status='pending')
        ├─ printer mode network → raw ESC/POS bytes (init, text cp437, feed+cut, drawer pulse on receipts) to host:port
        │                           → status 'printed' or 'failed' (+error) immediately
        ├─ printer mode windows → same bytes via winspool.drv (OpenPrinterW / WritePrinter RAW)
        ├─ printer mode browser → stays 'pending'
        └─ printer mode off     → 'skipped'
after commit: WS "state" + "print_jobs" broadcast
main POS UI (only device kind main_pos): fetches pending jobs → shows a 58/80mm-style paper preview →
   [Print] window.print() (print CSS isolates #print-root) → POST /api/print/jobs/{id} {status:'printed'}
   [Skip] → 'skipped'; [Mark failed] → 'failed' with note
```

Pending jobs live in SQLite, so they survive restarts and wait for the main POS to come back. Widths are per printer (default 42 chars; 32 for 58 mm, 42–48 for 80 mm). `₱` is printed as `PHP ` because ESC/POS code pages lack the peso sign.

Printer settings live in `settings` as JSON: `printer_receipt`, `printer_bar`, `printer_kitchen` with `{mode, width, host, port, printer_name}`.

## 10. Auth details

- Staff PINs: 4–6 digits, unique among active staff, hashed with PBKDF2-HMAC-SHA256 (120 000 iterations, random 16-byte salt). Login scans active staff and verifies in constant time per candidate; wrong PIN → `401 invalid_pin`.
- Staff sessions: random 256-bit token, 12-hour expiry, stored server-side (`staff_sessions`) with the device id; logout deletes it. Removing/deactivating a staff member deletes their sessions.
- Device tokens: random 256-bit, stored in `devices.token`; first paired device for the host PC is created lazily and only handed to localhost callers.
- Pairing codes: 6 random digits, 10-minute expiry, single use, stored on an unpaired `devices` row.
- No CORS restriction (`allow_origins=["*"]`) because the Android app loads from `file://` and talks to `http://<lan-ip>:8090`; this is acceptable only on a trusted LAN.

## 11. Failure modes & recovery

| Failure | Behaviour |
|---|---|
| Wi-Fi drop on tablet | Banner "Offline", cached floor still visible, mutations queued; auto-reconnect with 1 s→5 s backoff; queue replays on `hello`. |
| Main POS app restarted | Devices reconnect automatically; pending print jobs remain; SQLite WAL recovers. |
| Tablet app killed | `localStorage` keeps connection, staff session, queue and last snapshot; reopening resumes and replays. |
| Printer offline (network mode) | Job marked `failed` with error; ticket/KDS still created; staff can reprint from KDS (creates a new job). |
| Browser printer never acknowledged | Job stays `pending`; main POS shows a badge with pending count and auto-opens the preview when no other dialog is open. |
| Two staff edit the same table | Second action gets `409 conflict`; UI shows latest bill and a message; no silent overwrite. |
| Server clock/date rollover | Business date is the local calendar date at order creation; report selection is by business date. |
| Device revoked while online | Its WebSocket is closed with 4403 and tokens stop working; app asks to re-pair. |

## 12. Extension points

- **mDNS** responder can be added beside the UDP responder (`zeroconf`) without changing clients.
- **Inventory / recipes**: add `ingredients` and deduct on fire/serve inside the same SQLite transaction; KDS tickets already carry item ids.
- **Cloud backup / multi-branch**: SQLite file backup + change log (`audit_log` and `state_rev`) are natural export points.
- **QR-code pairing**: encode `cafepos://pair?host=IP&port=8090` and parse it in the Android shell to skip discovery.
