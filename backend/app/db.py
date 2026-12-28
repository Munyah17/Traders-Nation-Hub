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
    float_shield_percent REAL NOT NULL DEFAULT 1.5,
    micro_scalp_ack INTEGER NOT NULL DEFAULT 0,
    max_positions INTEGER NOT NULL DEFAULT 2,
    max_spread_points INTEGER NOT NULL DEFAULT 350,
    max_position_hold_hours INTEGER NOT NULL DEFAULT 4320,
    volatile_events_enabled INTEGER NOT NULL DEFAULT 0,
    volatile_event_risk_percent REAL NOT NULL DEFAULT 0.25,
    volatile_event_max_spread_points INTEGER NOT NULL DEFAULT 250,
    volatile_event_max_positions INTEGER NOT NULL DEFAULT 1,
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
    provider TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    fallback INTEGER NOT NULL DEFAULT 0,
    outcome_return_pct REAL,
    outcome_direction_correct INTEGER,
    outcome_evaluated_at TEXT,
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

CREATE TABLE IF NOT EXISTS market_bars (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    symbol TEXT NOT NULL,
    source_symbol TEXT NOT NULL DEFAULT '',
    timeframe TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    open REAL NOT NULL,
    high REAL NOT NULL,
    low REAL NOT NULL,
    close REAL NOT NULL,
    volume REAL NOT NULL DEFAULT 0,
    tick_volume REAL NOT NULL DEFAULT 0,
    ingested_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(source,symbol,timeframe,timestamp)
);

CREATE INDEX IF NOT EXISTS idx_market_bars_lookup
    ON market_bars(source,symbol,timeframe,timestamp);

CREATE TABLE IF NOT EXISTS macro_series (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    series_id TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    value REAL,
    metadata TEXT NOT NULL DEFAULT '{}',
    ingested_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(source,series_id,timestamp)
);

CREATE INDEX IF NOT EXISTS idx_macro_series_lookup
    ON macro_series(source,series_id,timestamp);

CREATE TABLE IF NOT EXISTS economic_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source TEXT NOT NULL,
    event_id TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    country TEXT NOT NULL DEFAULT '',
    currency TEXT NOT NULL DEFAULT '',
    importance TEXT NOT NULL DEFAULT '',
    actual REAL,
    forecast REAL,
    previous REAL,
    raw TEXT NOT NULL DEFAULT '{}',
    ingested_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(source,event_id)
);

CREATE INDEX IF NOT EXISTS idx_economic_events_time
    ON economic_events(timestamp);

CREATE TABLE IF NOT EXISTS volatile_event_approvals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    bot_id INTEGER NOT NULL REFERENCES bots(id) ON DELETE CASCADE,
    event_source TEXT NOT NULL,
    event_id TEXT NOT NULL,
    event_timestamp TEXT NOT NULL,
    event_title TEXT NOT NULL,
    symbol TEXT NOT NULL DEFAULT 'XAUUSD',
    approval_mode TEXT NOT NULL DEFAULT 'manual',
    risk_percent REAL NOT NULL DEFAULT 0.25,
    max_spread_points INTEGER NOT NULL DEFAULT 250,
    max_positions INTEGER NOT NULL DEFAULT 1,
    analysis TEXT NOT NULL DEFAULT '{}',
    explanation TEXT NOT NULL DEFAULT '',
    approved INTEGER NOT NULL DEFAULT 1,
    approved_by TEXT NOT NULL DEFAULT 'dashboard-user',
    approved_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    revoked_at TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(bot_id,event_source,event_id)
);

CREATE INDEX IF NOT EXISTS idx_volatile_event_approvals_time
    ON volatile_event_approvals(event_timestamp);

CREATE TABLE IF NOT EXISTS training_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL DEFAULT 'queued',
    symbol TEXT NOT NULL,
    timeframe TEXT NOT NULL,
    source TEXT NOT NULL,
    horizon_bars INTEGER NOT NULL DEFAULT 16,
    rows_total INTEGER NOT NULL DEFAULT 0,
    rows_train INTEGER NOT NULL DEFAULT 0,
    rows_test INTEGER NOT NULL DEFAULT 0,
    data_start TEXT NOT NULL DEFAULT '',
    data_end TEXT NOT NULL DEFAULT '',
    metrics TEXT NOT NULL DEFAULT '{}',
    config TEXT NOT NULL DEFAULT '{}',
    model_path TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    completed_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_training_runs_created
    ON training_runs(created_at);

CREATE TABLE IF NOT EXISTS broker_audit_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fingerprint TEXT NOT NULL UNIQUE,
    source_path TEXT NOT NULL,
    imported_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finished_at TEXT NOT NULL DEFAULT '',
    account_server TEXT NOT NULL DEFAULT '',
    company TEXT NOT NULL DEFAULT '',
    account_currency TEXT NOT NULL DEFAULT '',
    leverage INTEGER NOT NULL DEFAULT 0,
    connected INTEGER NOT NULL DEFAULT 0,
    max_bars INTEGER NOT NULL DEFAULT 0,
    row_count INTEGER NOT NULL DEFAULT 0,
    completed INTEGER NOT NULL DEFAULT 0,
    completion_state TEXT NOT NULL DEFAULT 'unknown',
    account_payload TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS broker_audit_rows (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES broker_audit_runs(id) ON DELETE CASCADE,
    section TEXT NOT NULL,
    symbol TEXT NOT NULL DEFAULT '',
    field_a TEXT NOT NULL DEFAULT '',
    field_b TEXT NOT NULL DEFAULT '',
    fields TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS idx_broker_audit_rows_run
    ON broker_audit_rows(run_id,section,symbol);

CREATE TABLE IF NOT EXISTS scalp_shadow_predictions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    model_path TEXT NOT NULL,
    symbol TEXT NOT NULL,
    timeframe TEXT NOT NULL,
    source TEXT NOT NULL,
    bar_timestamp TEXT NOT NULL,
    probability_long REAL NOT NULL,
    probability_short REAL NOT NULL,
    raw_signal TEXT NOT NULL,
    shadow_bias TEXT NOT NULL,
    validation_edge INTEGER NOT NULL DEFAULT 0,
    execution_mode TEXT NOT NULL DEFAULT 'shadow_only',
    outcome_hit TEXT NOT NULL DEFAULT '',
    outcome_bars_held INTEGER,
    outcome_net_r REAL,
    outcome_gross_r REAL,
    outcome_evaluated_at TEXT,
    payload TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(model_path,bar_timestamp)
);

CREATE INDEX IF NOT EXISTS idx_scalp_shadow_lookup
    ON scalp_shadow_predictions(symbol,timeframe,source,bar_timestamp);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS chat_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL DEFAULT 'New chat',
    account_id INTEGER REFERENCES accounts(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS chat_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL REFERENCES chat_sessions(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL DEFAULT '',
    tool_calls TEXT NOT NULL DEFAULT '[]',
    tool_call_id TEXT NOT NULL DEFAULT '',
    visible INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_chat_messages_session
    ON chat_messages(session_id,id);

CREATE TABLE IF NOT EXISTS chat_actions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL REFERENCES chat_sessions(id) ON DELETE CASCADE,
    message_id INTEGER NOT NULL DEFAULT 0,
    tool_call_id TEXT NOT NULL DEFAULT '',
    tool_name TEXT NOT NULL,
    arguments TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'pending',
    result TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    resolved_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_chat_actions_session
    ON chat_actions(session_id,status);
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
        if "max_position_hold_hours" not in bot_columns:
            conn.execute("ALTER TABLE bots ADD COLUMN max_position_hold_hours INTEGER NOT NULL DEFAULT 4320")
        if "volatile_events_enabled" not in bot_columns:
            conn.execute("ALTER TABLE bots ADD COLUMN volatile_events_enabled INTEGER NOT NULL DEFAULT 0")
        if "volatile_event_risk_percent" not in bot_columns:
            conn.execute("ALTER TABLE bots ADD COLUMN volatile_event_risk_percent REAL NOT NULL DEFAULT 0.25")
        if "volatile_event_max_spread_points" not in bot_columns:
            conn.execute("ALTER TABLE bots ADD COLUMN volatile_event_max_spread_points INTEGER NOT NULL DEFAULT 250")
        if "volatile_event_max_positions" not in bot_columns:
            conn.execute("ALTER TABLE bots ADD COLUMN volatile_event_max_positions INTEGER NOT NULL DEFAULT 1")
        if "float_shield_percent" not in bot_columns:
            conn.execute("ALTER TABLE bots ADD COLUMN float_shield_percent REAL NOT NULL DEFAULT 1.5")
        if "micro_scalp_ack" not in bot_columns:
            conn.execute("ALTER TABLE bots ADD COLUMN micro_scalp_ack INTEGER NOT NULL DEFAULT 0")
        audit_columns = {row[1] for row in conn.execute("PRAGMA table_info(broker_audit_runs)")}
        if "completed" not in audit_columns:
            conn.execute("ALTER TABLE broker_audit_runs ADD COLUMN completed INTEGER NOT NULL DEFAULT 0")
        if "completion_state" not in audit_columns:
            conn.execute("ALTER TABLE broker_audit_runs ADD COLUMN completion_state TEXT NOT NULL DEFAULT 'unknown'")
        decision_columns = {row[1] for row in conn.execute("PRAGMA table_info(ai_decisions)")}
        decision_migrations = [
            ("provider", "ALTER TABLE ai_decisions ADD COLUMN provider TEXT NOT NULL DEFAULT ''"),
            ("model", "ALTER TABLE ai_decisions ADD COLUMN model TEXT NOT NULL DEFAULT ''"),
            ("fallback", "ALTER TABLE ai_decisions ADD COLUMN fallback INTEGER NOT NULL DEFAULT 0"),
            ("outcome_return_pct", "ALTER TABLE ai_decisions ADD COLUMN outcome_return_pct REAL"),
            ("outcome_direction_correct", "ALTER TABLE ai_decisions ADD COLUMN outcome_direction_correct INTEGER"),
            ("outcome_evaluated_at", "ALTER TABLE ai_decisions ADD COLUMN outcome_evaluated_at TEXT"),
        ]
        for column, statement in decision_migrations:
            if column not in decision_columns:
                conn.execute(statement)
        scalp_columns = {row[1] for row in conn.execute("PRAGMA table_info(scalp_shadow_predictions)")}
        scalp_migrations = [
            ("outcome_hit", "ALTER TABLE scalp_shadow_predictions ADD COLUMN outcome_hit TEXT NOT NULL DEFAULT ''"),
            ("outcome_bars_held", "ALTER TABLE scalp_shadow_predictions ADD COLUMN outcome_bars_held INTEGER"),
            ("outcome_net_r", "ALTER TABLE scalp_shadow_predictions ADD COLUMN outcome_net_r REAL"),
            ("outcome_gross_r", "ALTER TABLE scalp_shadow_predictions ADD COLUMN outcome_gross_r REAL"),
            ("outcome_evaluated_at", "ALTER TABLE scalp_shadow_predictions ADD COLUMN outcome_evaluated_at TEXT"),
        ]
        for column, statement in scalp_migrations:
            if column not in scalp_columns:
                conn.execute(statement)
        chat_action_columns = {row[1] for row in conn.execute("PRAGMA table_info(chat_actions)")}
        if chat_action_columns and "message_id" not in chat_action_columns:
            conn.execute("ALTER TABLE chat_actions ADD COLUMN message_id INTEGER NOT NULL DEFAULT 0")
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
