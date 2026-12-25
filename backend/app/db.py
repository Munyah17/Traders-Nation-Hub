import sqlite3
from contextlib import closing
from pathlib import Path

from .config import DATA_DIR, DATABASE_PATH

SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    label TEXT NOT NULL,
    login TEXT NOT NULL,
    server TEXT NOT NULL,
    environment TEXT NOT NULL DEFAULT 'demo',
    broker_type TEXT NOT NULL DEFAULT 'auto',
    terminal_label TEXT NOT NULL DEFAULT 'primary',
    terminal_path TEXT NOT NULL DEFAULT '',
    data_path TEXT NOT NULL DEFAULT '',
    mcp_url TEXT NOT NULL DEFAULT 'http://127.0.0.1:22346/mcp',
    mcp_api_key_encrypted TEXT NOT NULL DEFAULT '',
    password_encrypted TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'configured',
    autostart INTEGER NOT NULL DEFAULT 0,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS bots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
    name TEXT NOT NULL,
    symbols TEXT NOT NULL,
    timeframe TEXT NOT NULL DEFAULT 'M15',
    strategy_mode TEXT NOT NULL DEFAULT 'adaptive',
    status TEXT NOT NULL DEFAULT 'stopped',
    ai_enabled INTEGER NOT NULL DEFAULT 1,
    autonomy_level TEXT NOT NULL DEFAULT 'guarded-autonomous',
    max_risk_percent REAL NOT NULL DEFAULT 0.5,
    max_daily_loss_percent REAL NOT NULL DEFAULT 2.0,
    max_drawdown_percent REAL NOT NULL DEFAULT 6.0,
    max_positions INTEGER NOT NULL DEFAULT 2,
    max_spread_points INTEGER NOT NULL DEFAULT 350,
    magic INTEGER NOT NULL DEFAULT 90241001,
    control_file TEXT NOT NULL DEFAULT 'MoneyMore_control.csv',
    status_file TEXT NOT NULL DEFAULT 'MoneyMore_status.json',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS ai_decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    bot_id INTEGER REFERENCES bots(id) ON DELETE CASCADE,
    account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
    symbol TEXT NOT NULL DEFAULT '',
    timeframe TEXT NOT NULL DEFAULT '',
    action TEXT NOT NULL,
    confidence REAL NOT NULL DEFAULT 0,
    risk_multiplier REAL NOT NULL DEFAULT 1,
    rationale TEXT NOT NULL,
    payload TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS risk_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    bot_id INTEGER REFERENCES bots(id) ON DELETE CASCADE,
    account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
    event_type TEXT NOT NULL,
    severity TEXT NOT NULL DEFAULT 'info',
    message TEXT NOT NULL,
    payload TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS equity_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account INTEGER NOT NULL DEFAULT 0,
    magic INTEGER NOT NULL DEFAULT 0,
    timestamp TEXT NOT NULL,
    equity REAL NOT NULL,
    balance REAL NOT NULL,
    floating_profit REAL NOT NULL DEFAULT 0,
    positions INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_equity_snapshots_unique
    ON equity_snapshots(account, magic, timestamp);

CREATE INDEX IF NOT EXISTS idx_equity_snapshots_time
    ON equity_snapshots(timestamp);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def connect() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DATABASE_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db() -> None:
    with closing(connect()) as conn:
        conn.executescript(SCHEMA)
        bot_columns = {row[1] for row in conn.execute("PRAGMA table_info(bots)")}
        if "magic" not in bot_columns:
            conn.execute("ALTER TABLE bots ADD COLUMN magic INTEGER NOT NULL DEFAULT 90241001")
        conn.commit()


def rows(query: str, params: tuple = ()) -> list[dict]:
    with closing(connect()) as conn:
        return [dict(row) for row in conn.execute(query, params).fetchall()]


def row(query: str, params: tuple = ()) -> dict | None:
    with closing(connect()) as conn:
        found = conn.execute(query, params).fetchone()
        return dict(found) if found else None


def execute(query: str, params: tuple = ()) -> int:
    with closing(connect()) as conn:
        with conn:
            cur = conn.execute(query, params)
        return int(cur.lastrowid or cur.rowcount)


def get_setting(key: str, default: str = "") -> str:
    found = row("SELECT value FROM settings WHERE key=?", (key,))
    return found["value"] if found else default


def set_setting(key: str, value: str) -> None:
    execute(
        "INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value),
    )
