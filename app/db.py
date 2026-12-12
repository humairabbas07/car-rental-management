import os
import sqlite3
import ssl
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple
from urllib.parse import parse_qs, unquote, urlparse

import pg8000.dbapi

from app.config import DEFAULT_DB_PATH, DEFAULT_SETTINGS, SECRET_SETTING_KEYS


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _resolve_target(db_path: Optional[str] = None) -> Tuple[str, str]:
    """Return ('postgres', dsn) or ('sqlite', file_path)."""
    target = db_path or os.environ.get("DATABASE_URL") or os.environ.get("DATABASE_PATH") or DEFAULT_DB_PATH
    if target.startswith("postgres://") or target.startswith("postgresql://"):
        return ("postgres", target)
    return ("sqlite", target)


def is_postgres(db_path: Optional[str] = None) -> bool:
    return _resolve_target(db_path)[0] == "postgres"


def _connect_postgres(dsn: str) -> Any:
    parsed = urlparse(dsn)
    qs = parse_qs(parsed.query)
    sslmode = (qs.get("sslmode", [""])[0] or "").lower()
    host = parsed.hostname or "localhost"

    ssl_context = None
    if sslmode in ("require", "verify-ca", "verify-full") or (
        not sslmode and host not in ("localhost", "127.0.0.1")
    ):
        ssl_context = ssl.create_default_context()
        if sslmode == "require" or not sslmode:
            ssl_context.check_hostname = False
            ssl_context.verify_mode = ssl.CERT_NONE

    return pg8000.dbapi.connect(
        user=unquote(parsed.username or "postgres"),
        password=unquote(parsed.password or ""),
        host=host,
        port=parsed.port or 5432,
        database=(parsed.path or "/postgres").lstrip("/") or "postgres",
        ssl_context=ssl_context,
        timeout=15,
    )


@contextmanager
def db_session(db_path: Optional[str] = None) -> Iterator[Tuple[str, Any]]:
    backend, target = _resolve_target(db_path)
    if backend == "postgres":
        conn = _connect_postgres(target)
    else:
        Path(target).parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(target, detect_types=sqlite3.PARSE_DECLTYPES, timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
    try:
        yield backend, conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _sql(backend: str, query: str) -> str:
    return query.replace("?", "%s") if backend == "postgres" else query


def _fetch_all(backend: str, conn: Any, query: str, params: Sequence[Any] = ()) -> List[Dict[str, Any]]:
    cur = conn.cursor()
    cur.execute(_sql(backend, query), tuple(params))
    rows = cur.fetchall()
    if backend == "sqlite":
        return [{k: r[k] for k in r.keys()} for r in rows]
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in rows]


def _fetch_one(backend: str, conn: Any, query: str, params: Sequence[Any] = ()) -> Optional[Dict[str, Any]]:
    rows = _fetch_all(backend, conn, query, params)
    return rows[0] if rows else None


def _execute(backend: str, conn: Any, query: str, params: Sequence[Any] = ()) -> int:
    cur = conn.cursor()
    cur.execute(_sql(backend, query), tuple(params))
    return cur.rowcount


def _insert_returning_id(backend: str, conn: Any, query: str, params: Sequence[Any] = ()) -> int:
    cur = conn.cursor()
    if backend == "postgres":
        cur.execute(_sql(backend, f"{query} RETURNING id"), tuple(params))
        row = cur.fetchone()
        return int(row[0])
    cur.execute(query, tuple(params))
    return int(cur.lastrowid)


def init_db(db_path: Optional[str] = None) -> None:
    with db_session(db_path) as (backend, conn):
        id_col = "SERIAL PRIMARY KEY" if backend == "postgres" else "INTEGER PRIMARY KEY AUTOINCREMENT"
        amount_col = "DOUBLE PRECISION" if backend == "postgres" else "REAL"
        stmts = [
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS customers (
                id {id_col},
                name TEXT NOT NULL,
                phone TEXT NOT NULL,
                driver_licence TEXT NOT NULL DEFAULT '',
                licence_expiry TEXT NOT NULL DEFAULT '',
                car_model TEXT NOT NULL DEFAULT '',
                rego TEXT NOT NULL DEFAULT '',
                rent_amount {amount_col} NOT NULL DEFAULT 0,
                currency TEXT NOT NULL DEFAULT 'AUD',
                send_target TEXT NOT NULL DEFAULT 'individual',
                whatsapp_group_name TEXT NOT NULL DEFAULT '',
                whatsapp_group_link TEXT NOT NULL DEFAULT '',
                frequency TEXT NOT NULL DEFAULT 'weekly',
                send_time TEXT NOT NULL DEFAULT '09:00',
                day_of_week INTEGER NOT NULL DEFAULT 4,
                day_of_month INTEGER NOT NULL DEFAULT 1,
                interval_days INTEGER NOT NULL DEFAULT 7,
                anchor_date TEXT NOT NULL DEFAULT '',
                timezone TEXT NOT NULL DEFAULT 'Australia/Sydney',
                custom_message TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'active',
                pending_manual_send INTEGER NOT NULL DEFAULT 0,
                next_run_at TEXT,
                last_sent_at TEXT,
                last_status TEXT DEFAULT '',
                last_paid_at TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS message_logs (
                id {id_col},
                customer_id INTEGER REFERENCES customers(id) ON DELETE SET NULL,
                customer_name TEXT NOT NULL,
                phone TEXT NOT NULL,
                provider TEXT NOT NULL,
                trigger_type TEXT NOT NULL DEFAULT 'scheduled',
                message_body TEXT NOT NULL,
                status TEXT NOT NULL,
                external_id TEXT DEFAULT '',
                error_message TEXT DEFAULT '',
                created_at TEXT NOT NULL
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS car_expenses (
                id {id_col},
                rego TEXT NOT NULL DEFAULT '',
                car_model TEXT NOT NULL DEFAULT '',
                category TEXT NOT NULL DEFAULT 'Servicing',
                amount {amount_col} NOT NULL DEFAULT 0,
                expense_date TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            )
            """,
            f"""
            CREATE TABLE IF NOT EXISTS rent_payments (
                id {id_col},
                customer_id INTEGER REFERENCES customers(id) ON DELETE SET NULL,
                customer_name TEXT NOT NULL DEFAULT '',
                rego TEXT NOT NULL DEFAULT '',
                car_model TEXT NOT NULL DEFAULT '',
                amount {amount_col} NOT NULL DEFAULT 0,
                payment_date TEXT NOT NULL,
                notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            )
            """,
            "CREATE INDEX IF NOT EXISTS idx_customers_status_next ON customers(status, next_run_at)",
            "CREATE INDEX IF NOT EXISTS idx_logs_created ON message_logs(created_at DESC)",
            "CREATE INDEX IF NOT EXISTS idx_expenses_date ON car_expenses(expense_date DESC)",
            "CREATE INDEX IF NOT EXISTS idx_payments_date ON rent_payments(payment_date DESC)",
        ]
        cur = conn.cursor()
        for stmt in stmts:
            cur.execute(stmt)

        # Lightweight column migrations for existing databases
        new_customer_cols = [
            ("pending_manual_send", "INTEGER NOT NULL DEFAULT 0"),
            ("driver_licence", "TEXT NOT NULL DEFAULT ''"),
            ("licence_expiry", "TEXT NOT NULL DEFAULT ''"),
            ("send_target", "TEXT NOT NULL DEFAULT 'individual'"),
            ("whatsapp_group_name", "TEXT NOT NULL DEFAULT ''"),
            ("whatsapp_group_link", "TEXT NOT NULL DEFAULT ''"),
        ]
        if backend == "sqlite":
            cols = {r["name"] for r in _fetch_all(backend, conn, "PRAGMA table_info(customers)")}
            for col_name, col_def in new_customer_cols:
                if col_name not in cols:
                    cur.execute(f"ALTER TABLE customers ADD COLUMN {col_name} {col_def}")
        else:
            for col_name, col_def in new_customer_cols:
                cur.execute(f"ALTER TABLE customers ADD COLUMN IF NOT EXISTS {col_name} {col_def}")

        now = utc_now_iso()
        for key, value in DEFAULT_SETTINGS.items():
            _execute(
                backend,
                conn,
                """
                INSERT INTO settings (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO NOTHING
                """,
                (key, str(value), now),
            )


def get_all_settings(db_path: Optional[str] = None, mask_secrets: bool = False) -> Dict[str, Any]:
    with db_session(db_path) as (backend, conn):
        rows = _fetch_all(backend, conn, "SELECT key, value FROM settings")
        data: Dict[str, Any] = dict(DEFAULT_SETTINGS)
        for row in rows:
            data[row["key"]] = row["value"]

        if mask_secrets:
            for secret_key in SECRET_SETTING_KEYS:
                raw = str(data.get(secret_key, "") or "")
                data[f"{secret_key}_configured"] = bool(raw)
                data[secret_key] = f"••••{raw[-4:]}" if len(raw) >= 4 else ("••••" if raw else "")
        return data


def update_settings(updates: Dict[str, Any], db_path: Optional[str] = None) -> Dict[str, Any]:
    now = utc_now_iso()
    with db_session(db_path) as (backend, conn):
        for key, value in updates.items():
            if key not in DEFAULT_SETTINGS:
                continue
            str_val = "" if value is None else str(value).strip()
            if key in SECRET_SETTING_KEYS and str_val.startswith("••••"):
                continue
            _execute(
                backend,
                conn,
                """
                INSERT INTO settings (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                """,
                (key, str_val, now),
            )
    return get_all_settings(db_path=db_path, mask_secrets=True)


def list_customers(db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    with db_session(db_path) as (backend, conn):
        return _fetch_all(
            backend,
            conn,
            """
            SELECT * FROM customers
            ORDER BY
                CASE WHEN pending_manual_send = 1 THEN 0 ELSE 1 END,
                CASE status WHEN 'active' THEN 0 WHEN 'paused' THEN 1 ELSE 2 END,
                COALESCE(next_run_at, '9999') ASC,
                id DESC
            """,
        )


def get_customer(customer_id: int, db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    with db_session(db_path) as (backend, conn):
        return _fetch_one(backend, conn, "SELECT * FROM customers WHERE id = ?", (customer_id,))


def create_customer(data: Dict[str, Any], db_path: Optional[str] = None) -> Dict[str, Any]:
    now = utc_now_iso()
    with db_session(db_path) as (backend, conn):
        customer_id = _insert_returning_id(
            backend,
            conn,
            """
            INSERT INTO customers (
                name, phone, driver_licence, licence_expiry,
                car_model, rego, rent_amount, currency,
                send_target, whatsapp_group_name, whatsapp_group_link,
                frequency, send_time, day_of_week, day_of_month, interval_days,
                anchor_date, timezone, custom_message, notes, status,
                pending_manual_send, next_run_at, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                data["name"],
                data["phone"],
                data.get("driver_licence", ""),
                data.get("licence_expiry", ""),
                data.get("car_model", ""),
                data.get("rego", ""),
                float(data.get("rent_amount", 0)),
                data.get("currency", "AUD"),
                data.get("send_target", "individual"),
                data.get("whatsapp_group_name", ""),
                data.get("whatsapp_group_link", ""),
                data.get("frequency", "weekly"),
                data.get("send_time", "09:00"),
                int(data.get("day_of_week", 4)),
                int(data.get("day_of_month", 1)),
                int(data.get("interval_days", 7)),
                data.get("anchor_date", ""),
                data.get("timezone", "Australia/Sydney"),
                data.get("custom_message", ""),
                data.get("notes", ""),
                data.get("status", "active"),
                int(data.get("pending_manual_send", 0)),
                data.get("next_run_at"),
                now,
                now,
            ),
        )
    created = get_customer(customer_id, db_path=db_path)
    assert created is not None
    return created


def update_customer(customer_id: int, data: Dict[str, Any], db_path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    allowed = {
        "name",
        "phone",
        "driver_licence",
        "licence_expiry",
        "car_model",
        "rego",
        "rent_amount",
        "currency",
        "send_target",
        "whatsapp_group_name",
        "whatsapp_group_link",
        "frequency",
        "send_time",
        "day_of_week",
        "day_of_month",
        "interval_days",
        "anchor_date",
        "timezone",
        "custom_message",
        "notes",
        "status",
        "pending_manual_send",
        "next_run_at",
        "last_sent_at",
        "last_status",
        "last_paid_at",
    }
    fields = {k: v for k, v in data.items() if k in allowed}
    if not fields:
        return get_customer(customer_id, db_path=db_path)
    fields["updated_at"] = utc_now_iso()

    assignments = ", ".join(f"{k} = ?" for k in fields.keys())
    values = list(fields.values()) + [customer_id]

    with db_session(db_path) as (backend, conn):
        _execute(backend, conn, f"UPDATE customers SET {assignments} WHERE id = ?", values)
    return get_customer(customer_id, db_path=db_path)


def delete_customer(customer_id: int, db_path: Optional[str] = None) -> bool:
    with db_session(db_path) as (backend, conn):
        return _execute(backend, conn, "DELETE FROM customers WHERE id = ?", (customer_id,)) > 0


def get_due_customers(now_iso: Optional[str] = None, db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    cutoff = now_iso or utc_now_iso()
    with db_session(db_path) as (backend, conn):
        return _fetch_all(
            backend,
            conn,
            """
            SELECT * FROM customers
            WHERE status = 'active'
              AND next_run_at IS NOT NULL
              AND next_run_at != ''
              AND next_run_at <= ?
            ORDER BY next_run_at ASC
            """,
            (cutoff,),
        )


def add_message_log(
    customer_id: Optional[int],
    customer_name: str,
    phone: str,
    provider: str,
    trigger_type: str,
    message_body: str,
    status: str,
    external_id: str = "",
    error_message: str = "",
    db_path: Optional[str] = None,
) -> Dict[str, Any]:
    now = utc_now_iso()
    with db_session(db_path) as (backend, conn):
        log_id = _insert_returning_id(
            backend,
            conn,
            """
            INSERT INTO message_logs (
                customer_id, customer_name, phone, provider, trigger_type,
                message_body, status, external_id, error_message, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                customer_id,
                customer_name,
                phone,
                provider,
                trigger_type,
                message_body,
                status,
                external_id,
                error_message,
                now,
            ),
        )
        row = _fetch_one(backend, conn, "SELECT * FROM message_logs WHERE id = ?", (log_id,))
        assert row is not None
        return row


def list_message_logs(
    limit: int = 50,
    status_filter: Optional[str] = None,
    customer_id: Optional[int] = None,
    db_path: Optional[str] = None,
) -> List[Dict[str, Any]]:
    clauses: List[str] = []
    params: List[Any] = []
    if status_filter:
        clauses.append("status = ?")
        params.append(status_filter)
    if customer_id is not None:
        clauses.append("customer_id = ?")
        params.append(customer_id)
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    params.append(limit)
    with db_session(db_path) as (backend, conn):
        return _fetch_all(
            backend,
            conn,
            f"SELECT * FROM message_logs {where_sql} ORDER BY id DESC LIMIT ?",
            params,
        )


def add_car_expense(data: Dict[str, Any], db_path: Optional[str] = None) -> Dict[str, Any]:
    now = utc_now_iso()
    with db_session(db_path) as (backend, conn):
        exp_id = _insert_returning_id(
            backend,
            conn,
            """
            INSERT INTO car_expenses (
                rego, car_model, category, amount, expense_date, description, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                (data.get("rego") or "").strip().upper(),
                (data.get("car_model") or "").strip(),
                (data.get("category") or "Other").strip(),
                float(data.get("amount") or 0),
                data["expense_date"],
                (data.get("description") or "").strip(),
                now,
            ),
        )
        row = _fetch_one(backend, conn, "SELECT * FROM car_expenses WHERE id = ?", (exp_id,))
        assert row is not None
        return row


def list_car_expenses(limit: int = 200, db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    with db_session(db_path) as (backend, conn):
        return _fetch_all(
            backend,
            conn,
            "SELECT * FROM car_expenses ORDER BY expense_date DESC, id DESC LIMIT ?",
            (limit,),
        )


def delete_car_expense(expense_id: int, db_path: Optional[str] = None) -> bool:
    with db_session(db_path) as (backend, conn):
        return _execute(backend, conn, "DELETE FROM car_expenses WHERE id = ?", (expense_id,)) > 0


def add_rent_payment(data: Dict[str, Any], db_path: Optional[str] = None) -> Dict[str, Any]:
    now = utc_now_iso()
    with db_session(db_path) as (backend, conn):
        pay_id = _insert_returning_id(
            backend,
            conn,
            """
            INSERT INTO rent_payments (
                customer_id, customer_name, rego, car_model, amount, payment_date, notes, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                data.get("customer_id"),
                (data.get("customer_name") or "").strip(),
                (data.get("rego") or "").strip().upper(),
                (data.get("car_model") or "").strip(),
                float(data.get("amount") or 0),
                data["payment_date"],
                (data.get("notes") or "").strip(),
                now,
            ),
        )
        row = _fetch_one(backend, conn, "SELECT * FROM rent_payments WHERE id = ?", (pay_id,))
        assert row is not None
        return row


def list_rent_payments(limit: int = 200, db_path: Optional[str] = None) -> List[Dict[str, Any]]:
    with db_session(db_path) as (backend, conn):
        return _fetch_all(
            backend,
            conn,
            "SELECT * FROM rent_payments ORDER BY payment_date DESC, id DESC LIMIT ?",
            (limit,),
        )


def delete_rent_payment(payment_id: int, db_path: Optional[str] = None) -> bool:
    with db_session(db_path) as (backend, conn):
        return _execute(backend, conn, "DELETE FROM rent_payments WHERE id = ?", (payment_id,)) > 0
