# CafePOS — Database Schema

SQLite database `cafepos.db` (WAL mode, `foreign_keys=ON`). The authoritative DDL is [`server/schema.sql`](../server/schema.sql); this page is a readable map.

## Conventions

- **Money** — integer **centavos** (`₱1.00 = 100`). Negative values only for modifier price deltas.
- **Time** — local wall-clock text `YYYY-MM-DD HH:MM:SS`; dates `YYYY-MM-DD`.
- **business_date** — the day a bill/payment is counted in; taken from the calendar date when the bill opens and never changed afterwards.
- **Optimistic lock** — `orders.rev` increments on every change to the bill, its items, discount or payments.
- **History** — names/prices/categories are snapshotted onto `order_items` and ticket text, so renaming or hiding menu items never rewrites past bills.
- **Sequences** — `sequences(name, value)` issues daily order numbers (`order:YYYY-MM-DD`), daily ticket numbers (`ticket:YYYY-MM-DD`) and daily receipt numbers (`receipt:YYYY-MM-DD`).
- **Settings** — `settings(key, value)` key/value store; structured values (printers) are JSON strings.

## Tables

### Identity & access

| Table | Purpose | Key columns |
|---|---|---|
| `staff` | Staff who sign in with a PIN | `name`, `role` (`admin/manager/cashier/barista/server`), `pin_hash` (PBKDF2-SHA256), `is_active` |
| `staff_sessions` | Active PIN sessions | `token` (PK), `staff_id`, `device_id`, `expires_at` (12 h) |
| `devices` | Main POS, paired tablets, KDS displays | `name` (unique), `kind` (`main_pos/tablet/kds`), `token` (device secret), `pairing_code` + `pairing_expires_at` (while unpaired), `revoked`, `model`, `app_version`, `last_ip`, `last_seen_at` |

### Menu

| Table | Purpose | Key columns |
|---|---|---|
| `categories` | Menu sections | `name`, `station` (`bar/kitchen/none`), `sort_order`, `is_active` |
| `products` | Sellable items | `category_id`, `name`, `description`, `price_centavos`, `station`, `sort_order`, `is_active` |
| `modifier_groups` | Option sets (Size, Milk, Syrups…) | `name`, `selection_type` (`single/multi`), `is_required`, `min_select`, `max_select`, `is_active` |
| `modifiers` | Options inside a group | `group_id`, `name`, `price_delta_centavos`, `sort_order`, `is_active` |
| `product_modifier_groups` | Which groups a product offers | `(product_id, group_id)` PK, `sort_order` |

Selection rules enforced by the server: single groups always `max=1`; required groups need at least `max(1, min_select)` selections; selection count ≤ `max_select`; modifiers must belong to groups linked to the product.

### Floor & orders

| Table | Purpose | Key columns |
|---|---|---|
| `tables` | Floor plan | `name` (unique), `zone`, `seats`, `sort_order`, `is_active` |
| `orders` | Bills | `order_no` (unique, e.g. `20270101-004`), `type` (`dine_in/takeaway`), `table_id`, `status` (`open/bill_requested/closed/voided/merged`), `guests`, `server_id`/`server_name`, `note`, `business_date`, `opened_at`, `closed_at`, `closed_by`, `discount_type` (`percent/amount`), `discount_value`, `discount_reason`, `discount_by`, snapshot rates (`tax_rate`, `service_rate`, `tax_mode`), computed totals (`subtotal_centavos`, `discount_centavos`, `service_centavos`, `tax_centavos`, `total_centavos`, `paid_centavos`, `change_centavos`), `receipt_no`, `rev`, `merged_into_id` |
| `tickets` | One fired batch per station | `order_id`, `ticket_no`, `station` (`bar/kitchen`), `business_date`, `text` (rendered ESC/POS text snapshot for reprints), `created_at`, `created_by` |
| `order_items` | Lines on a bill | `order_id`, `product_id`, `name`, `category_name`, `station`, `qty`, `unit_price_centavos` (base + modifiers), `base_price_centavos`, `modifiers_json` (`[{modifier_id, group_id, group, name, price_delta_centavos}]`), `note`, `status` (`pending/fired/ready/served/voided`), `comped`, `comp_reason`, `void_kind` (`void/comp`), `void_reason`, `voided_by`, `voided_at`, `seat`, `course` (`drinks/food`), `ticket_id`, `ticket_no`, `added_by`, `created_at`, `fired_at`, `ready_at`, `served_at`, `line_total_centavos` (0 when voided/comped) |
| `payments` | One row per tender | `order_id`, `method` (`cash/card/gcash/ewallet/other`), `amount_centavos` (applied to bill), `tendered_centavos`, `change_centavos`, `reference`, `created_at`, `cashier`, `business_date` |

Notes:

- `order_items.status` flow: `pending` (held, editable, deletable) → `fired` → `ready` → `served`; `voided` is terminal. A **comp** keeps the item's preparation status, sets `comped=1` and `line_total_centavos=0`.
- KDS tickets are derived live: `order_items` with `ticket_id IS NOT NULL AND status IN ('fired','ready')` on active orders, grouped by `ticket_id`.
- Merging moves `order_items` and `tickets` to the target bill and marks the source `merged`. Splitting moves selected items to a new order (new order number). Split and merge are refused when the source has payments.

### Printing, audit & sync

| Table | Purpose | Key columns |
|---|---|---|
| `print_jobs` | Durable print queue | `kind` (`ticket/bill/receipt`), `station`, `order_id`, `ticket_id`, `payload_text`, `status` (`pending/printed/failed/skipped`), `error`, `created_at`, `printed_at`, `created_by` |
| `z_readings` | Archived Z-reports | `business_date` (PK), `data_json`, `closed_at`, `closed_by` |
| `audit_log` | Who did what | `at`, `staff_id`, `actor`, `role`, `device`, `action` (`item_voided`, `item_comped`, `order_voided`, `discount_changed`, `order_split`, `orders_merged`, `table_transferred`, `checkout_completed`, `payment_recorded`, `z_reading`, `settings_updated`, …), `entity`, `entity_id`, `detail_json` |
| `action_log` | Idempotency ledger for queued tablet actions | `action_id` (PK), `device_id`, `type`, `response_json`, `created_at` (pruned after 7 days) |
| `sequences` | Daily counters | `name` (PK), `value` |
| `settings` | Configuration | `key` (PK), `value` — e.g. `shop_name`, `tax_mode`, `tax_rate`, `service_charge_rate`, `printer_receipt`, `printer_bar`, `printer_kitchen`, `state_rev` |

Key `settings` keys:

| Key | Example | Meaning |
|---|---|---|
| `tax_mode` | `inclusive` | `inclusive`, `exclusive` or `none` |
| `tax_rate` | `12` | VAT/tax percent |
| `service_charge_rate` | `0` | Service charge percent added after discount |
| `printer_receipt` / `printer_bar` / `printer_kitchen` | `{"mode":"browser","width":42,"host":"","port":9100,"printer_name":""}` | Printer channel configuration |
| `state_rev` | `128` | Global snapshot revision, bumped on every broadcast |

## Relationships (simplified)

```
staff ─┬─< staff_sessions >─ devices
       ├─< orders (server_id)
       └─< audit_log

categories ─< products ─< product_modifier_groups >─ modifier_groups ─< modifiers

tables ─< orders ─┬─< order_items >─ products
                  │        └── ticket_id ──> tickets
                  ├─< tickets
                  └─< payments

orders ── orders.merged_into_id (self)

z_readings (standalone archive)      action_log / audit_log / print_jobs (standalone + loose ids)
```

## Derived values (kept in sync by `services/orders._recalc`)

- `orders.subtotal_centavos` = Σ `line_total_centavos` of non-voided items.
- `discount_centavos`, `service_centavos`, `tax_centavos`, `total_centavos` from `compute_totals` (see ARCHITECTURE §7).
- `paid_centavos` / `change_centavos` = Σ payments.
- Table state is **not stored**: a table is *occupied* when an `open` bill references it, *bill requested* when that bill is `bill_requested`, otherwise *available*.

## Backup, reset & inspection

- Live database files: `cafepos.db`, `cafepos.db-wal`, `cafepos.db-shm` in the data folder (`./data` from source; `%LOCALAPPDATA%\CafePOS` for the packaged Windows exe unless `--data-dir` is given).
- **Backup:** close the app, copy the whole data folder. Restoring = copy it back.
- **Inspect:** any SQLite tool (e.g. *DB Browser for SQLite*) can open `cafepos.db` read-only while the POS runs (WAL allows concurrent readers).
- **Forgot a PIN / lockout:** stop the app and run from the project folder:
  `python scripts/reset_pin.py --data-dir <data-folder> --staff Admin --pin 1234` (lists staff with `--list`).
- **Reset to a fresh demo shop:** stop the app, delete the data folder, start again.
