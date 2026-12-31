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
    autonomy_level TEXT NOT NULL DEFAULT 'full-autonomous',
    max_risk_percent REAL NOT NULL DEFAULT 0.5,
    max_daily_loss_percent REAL NOT NULL DEFAULT 2.0,
    max_drawdown_percent REAL NOT NULL DEFAULT 6.0,
    float_shield_percent REAL NOT NULL DEFAULT 1.5,
    atr_stop_mult REAL NOT NULL DEFAULT 0,
    atr_target_mult REAL NOT NULL DEFAULT 0,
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
    prediction_target TEXT NOT NULL DEFAULT '',
    prediction_horizon_bars INTEGER,
    reference_price REAL,
    reference_bar_timestamp TEXT NOT NULL DEFAULT '',
    reference_source TEXT NOT NULL DEFAULT '',
    feature_version TEXT NOT NULL DEFAULT '',
    execution_owner TEXT NOT NULL DEFAULT '',
    expected_round_trip_cost_pct REAL,
    applied INTEGER NOT NULL DEFAULT 0,
    control_version INTEGER,
    outcome_return_pct REAL,
    outcome_direction_correct INTEGER,
    outcome_horizon_bars INTEGER,
    outcome_reference_price REAL,
    outcome_cost_adjusted_return_pct REAL,
    outcome_cost_exceeded INTEGER,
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
    spread_points REAL,
    spread_price REAL,
    point_size REAL,
    spread_provenance TEXT NOT NULL DEFAULT 'unavailable',
    broker_server TEXT NOT NULL DEFAULT '',
    broker_company TEXT NOT NULL DEFAULT '',
    account_login INTEGER NOT NULL DEFAULT 0,
    server_timezone_model TEXT NOT NULL DEFAULT '',
    import_batch TEXT NOT NULL DEFAULT '',
    ingested_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(source,symbol,timeframe,timestamp)
);

CREATE INDEX IF NOT EXISTS idx_market_bars_lookup
    ON market_bars(source,symbol,timeframe,timestamp);

CREATE TABLE IF NOT EXISTS symbol_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    export_batch TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'mt5',
    symbol TEXT NOT NULL,
    source_symbol TEXT NOT NULL DEFAULT '',
    day_of_week INTEGER NOT NULL,
    session_index INTEGER NOT NULL,
    session_type TEXT NOT NULL,
    start_seconds INTEGER NOT NULL,
    end_seconds INTEGER NOT NULL,
    broker_server TEXT NOT NULL DEFAULT '',
    broker_company TEXT NOT NULL DEFAULT '',
    account_login INTEGER NOT NULL DEFAULT 0,
    server_timezone_model TEXT NOT NULL DEFAULT '',
    exported_at_server TEXT NOT NULL DEFAULT '',
    raw TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(export_batch,source,symbol,broker_server,account_login,day_of_week,session_index,session_type)
);

CREATE INDEX IF NOT EXISTS idx_symbol_sessions_lookup
    ON symbol_sessions(source,symbol,broker_server,account_login,created_at);

CREATE TABLE IF NOT EXISTS tester_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fingerprint TEXT NOT NULL UNIQUE,
    report_path TEXT NOT NULL,
    report_name TEXT NOT NULL DEFAULT '',
    symbol TEXT NOT NULL DEFAULT '',
    timeframe TEXT NOT NULL DEFAULT '',
    date_from TEXT NOT NULL DEFAULT '',
    date_to TEXT NOT NULL DEFAULT '',
    model INTEGER,
    deposit REAL,
    currency TEXT NOT NULL DEFAULT '',
    leverage TEXT NOT NULL DEFAULT '',
    input_hash TEXT NOT NULL DEFAULT '',
    telemetry_path TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '{}',
    metadata TEXT NOT NULL DEFAULT '{}',
    imported_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_tester_runs_imported
    ON tester_runs(imported_at);

CREATE TABLE IF NOT EXISTS tester_round_trips (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES tester_runs(id) ON DELETE CASCADE,
    sequence INTEGER NOT NULL,
    symbol TEXT NOT NULL DEFAULT '',
    timeframe TEXT NOT NULL DEFAULT '',
    direction TEXT NOT NULL DEFAULT '',
    volume REAL NOT NULL DEFAULT 0,
    open_time TEXT NOT NULL DEFAULT '',
    close_time TEXT NOT NULL DEFAULT '',
    open_price REAL,
    close_price REAL,
    profit REAL NOT NULL DEFAULT 0,
    commission REAL NOT NULL DEFAULT 0,
    swap REAL NOT NULL DEFAULT 0,
    intended_price REAL,
    executed_price REAL,
    stop_price REAL,
    target_price REAL,
    entry_deal INTEGER NOT NULL DEFAULT 0,
    exit_deal INTEGER NOT NULL DEFAULT 0,
    entry_order INTEGER NOT NULL DEFAULT 0,
    exit_order INTEGER NOT NULL DEFAULT 0,
    entry_comment TEXT NOT NULL DEFAULT '',
    exit_comment TEXT NOT NULL DEFAULT '',
    duration_minutes REAL,
    pairing_method TEXT NOT NULL DEFAULT 'report-fifo',
    payload TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(run_id,entry_deal,exit_deal)
);

CREATE INDEX IF NOT EXISTS idx_tester_round_trips_run
    ON tester_round_trips(run_id,symbol,close_time);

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

CREATE TABLE IF NOT EXISTS training_datasets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fingerprint TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL,
    symbol TEXT NOT NULL DEFAULT '',
    timeframe TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    horizon_bars INTEGER NOT NULL DEFAULT 0,
    rows_total INTEGER NOT NULL DEFAULT 0,
    feature_count INTEGER NOT NULL DEFAULT 0,
    feature_hash TEXT NOT NULL DEFAULT '',
    label_definition TEXT NOT NULL DEFAULT '',
    label_version TEXT NOT NULL DEFAULT '',
    cost_model TEXT NOT NULL DEFAULT '{}',
    validation_method TEXT NOT NULL DEFAULT '',
    purge_bars INTEGER NOT NULL DEFAULT 0,
    embargo_bars INTEGER NOT NULL DEFAULT 0,
    data_start TEXT NOT NULL DEFAULT '',
    data_end TEXT NOT NULL DEFAULT '',
    data_sha256 TEXT NOT NULL DEFAULT '',
    manifest TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_training_datasets_lookup
    ON training_datasets(kind,symbol,timeframe,source,created_at);

CREATE TABLE IF NOT EXISTS model_registry (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    training_run_id INTEGER REFERENCES training_runs(id) ON DELETE SET NULL,
    job_id TEXT NOT NULL DEFAULT '',
    artifact_type TEXT NOT NULL,
    model_path TEXT NOT NULL UNIQUE,
    symbol TEXT NOT NULL DEFAULT '',
    timeframe TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT 'challenger',
    status TEXT NOT NULL DEFAULT 'shadow_candidate',
    validation_edge INTEGER NOT NULL DEFAULT 0,
    validation_summary TEXT NOT NULL DEFAULT '{}',
    dataset_fingerprint TEXT NOT NULL DEFAULT '',
    artifact_sha256 TEXT NOT NULL DEFAULT '',
    replaced_champion_id INTEGER,
    manifest TEXT NOT NULL DEFAULT '{}',
    review_reason TEXT NOT NULL DEFAULT '',
    reviewed_at TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_model_registry_lookup
    ON model_registry(artifact_type,symbol,timeframe,source,status,role);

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
    raw_probability_long REAL,
    raw_probability_short REAL,
    calibration_method TEXT NOT NULL DEFAULT '',
    label_version TEXT NOT NULL DEFAULT '',
    raw_signal TEXT NOT NULL,
    shadow_bias TEXT NOT NULL,
    validation_edge INTEGER NOT NULL DEFAULT 0,
    execution_mode TEXT NOT NULL DEFAULT 'shadow_only',
    outcome_hit TEXT NOT NULL DEFAULT '',
    outcome_bars_held INTEGER,
    outcome_net_r REAL,
    outcome_gross_r REAL,
    outcome_type TEXT NOT NULL DEFAULT '',
    outcome_evaluated_at TEXT,
    payload TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(model_path,bar_timestamp)
);

CREATE INDEX IF NOT EXISTS idx_scalp_shadow_lookup
    ON scalp_shadow_predictions(symbol,timeframe,source,bar_timestamp);

CREATE TABLE IF NOT EXISTS scalp_shadow_outcomes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    prediction_id INTEGER NOT NULL,
    model_path TEXT NOT NULL,
    symbol TEXT NOT NULL,
    timeframe TEXT NOT NULL,
    source TEXT NOT NULL,
    bar_timestamp TEXT NOT NULL,
    side TEXT NOT NULL,
    outcome_role TEXT NOT NULL,
    label_version TEXT NOT NULL DEFAULT '',
    hit TEXT NOT NULL DEFAULT '',
    bars_held INTEGER,
    entry_price REAL,
    stop_distance REAL,
    target_distance REAL,
    spread_price REAL,
    spread_provenance TEXT NOT NULL DEFAULT '',
    gross_r REAL,
    net_r REAL,
    payload TEXT NOT NULL DEFAULT '{}',
    evaluated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(prediction_id,side,label_version)
);

CREATE INDEX IF NOT EXISTS idx_scalp_shadow_outcomes_lookup
    ON scalp_shadow_outcomes(symbol,timeframe,source,bar_timestamp,side);

CREATE TABLE IF NOT EXISTS trade_learning_round_trips (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account INTEGER NOT NULL DEFAULT 0,
    magic INTEGER NOT NULL DEFAULT 0,
    position_id INTEGER NOT NULL,
    symbol TEXT NOT NULL DEFAULT '',
    direction TEXT NOT NULL DEFAULT '',
    volume REAL NOT NULL DEFAULT 0,
    open_time TEXT NOT NULL DEFAULT '',
    close_time TEXT NOT NULL DEFAULT '',
    open_day TEXT NOT NULL DEFAULT '',
    close_day TEXT NOT NULL DEFAULT '',
    open_price REAL,
    close_price REAL,
    profit REAL NOT NULL DEFAULT 0,
    commission REAL NOT NULL DEFAULT 0,
    swap REAL NOT NULL DEFAULT 0,
    cost_amount REAL NOT NULL DEFAULT 0,
    gross_before_cost REAL NOT NULL DEFAULT 0,
    closed INTEGER NOT NULL DEFAULT 0,
    entry_ticket INTEGER NOT NULL DEFAULT 0,
    entry_order INTEGER NOT NULL DEFAULT 0,
    exit_ticket INTEGER NOT NULL DEFAULT 0,
    exit_order INTEGER NOT NULL DEFAULT 0,
    entry_comment TEXT NOT NULL DEFAULT '',
    exit_comment TEXT NOT NULL DEFAULT '',
    setup TEXT NOT NULL DEFAULT '',
    strategy_mode TEXT NOT NULL DEFAULT '',
    timeframe TEXT NOT NULL DEFAULT '',
    spread_points REAL,
    slippage_points REAL,
    intended_price REAL,
    executed_price REAL,
    stop_price REAL,
    target_price REAL,
    control_version INTEGER,
    event_phase INTEGER,
    minutes_to_session_end REAL,
    exit_reason TEXT NOT NULL DEFAULT '',
    duration_minutes REAL,
    open_hour INTEGER,
    close_hour INTEGER,
    open_weekday INTEGER,
    close_weekday INTEGER,
    attribution TEXT NOT NULL DEFAULT '',
    market_context TEXT NOT NULL DEFAULT '{}',
    ai_decision_id INTEGER,
    shadow_prediction_id INTEGER,
    mfe_price REAL,
    mae_price REAL,
    mfe_atr REAL,
    mae_atr REAL,
    excursion_bars INTEGER NOT NULL DEFAULT 0,
    outcome_category TEXT NOT NULL DEFAULT '',
    attribution_confidence TEXT NOT NULL DEFAULT 'low',
    attribution_reason TEXT NOT NULL DEFAULT '',
    payload TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(account,magic,position_id)
);

CREATE INDEX IF NOT EXISTS idx_trade_learning_trips_close
    ON trade_learning_round_trips(close_day,closed,profit);

CREATE INDEX IF NOT EXISTS idx_trade_learning_trips_setup
    ON trade_learning_round_trips(symbol,setup,closed);

CREATE TABLE IF NOT EXISTS trade_learning_daily_reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account INTEGER NOT NULL DEFAULT 0,
    magic INTEGER NOT NULL DEFAULT 0,
    day TEXT NOT NULL,
    trades INTEGER NOT NULL DEFAULT 0,
    wins INTEGER NOT NULL DEFAULT 0,
    losses INTEGER NOT NULL DEFAULT 0,
    net_profit REAL NOT NULL DEFAULT 0,
    gross_profit REAL NOT NULL DEFAULT 0,
    gross_loss REAL NOT NULL DEFAULT 0,
    expectancy REAL,
    profit_factor REAL,
    payoff_ratio REAL,
    cost_amount REAL NOT NULL DEFAULT 0,
    cost_share_of_gross_profit REAL,
    worst_loss REAL NOT NULL DEFAULT 0,
    worst_loss_share_of_gross_profit REAL,
    max_losing_streak INTEGER NOT NULL DEFAULT 0,
    recommendations TEXT NOT NULL DEFAULT '[]',
    payload TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(account,magic,day)
);

CREATE INDEX IF NOT EXISTS idx_trade_learning_daily_day
    ON trade_learning_daily_reviews(day);

CREATE TABLE IF NOT EXISTS knowledge_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    source_uri TEXT NOT NULL DEFAULT '',
    filename TEXT NOT NULL DEFAULT '',
    mime_type TEXT NOT NULL DEFAULT '',
    sha256 TEXT NOT NULL DEFAULT '',
    byte_size INTEGER NOT NULL DEFAULT 0,
    data_role TEXT NOT NULL DEFAULT 'auto',
    training_use TEXT NOT NULL DEFAULT 'reference',
    detected_format TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'stored',
    storage_path TEXT NOT NULL DEFAULT '',
    extracted_text TEXT NOT NULL DEFAULT '',
    ingest_report TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_knowledge_items_created
    ON knowledge_items(created_at);

CREATE INDEX IF NOT EXISTS idx_knowledge_items_use
    ON knowledge_items(training_use,status);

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

CREATE TABLE IF NOT EXISTS mt5_symbol_contracts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    symbol TEXT NOT NULL,
    digits INTEGER,
    point REAL,
    tick_size REAL,
    tick_value REAL,
    volume_min REAL,
    volume_max REAL,
    volume_step REAL,
    stops_level INTEGER,
    freeze_level INTEGER,
    spread_points REAL,
    raw TEXT NOT NULL DEFAULT '{}',
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(account_id,symbol)
);
"""


def connect() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DATABASE_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def migrate_trade_learning_round_trips(conn: sqlite3.Connection) -> None:
    learning_columns = {row[1] for row in conn.execute("PRAGMA table_info(trade_learning_round_trips)")}
    learning_migrations = {
        "account": "ALTER TABLE trade_learning_round_trips ADD COLUMN account INTEGER NOT NULL DEFAULT 0",
        "magic": "ALTER TABLE trade_learning_round_trips ADD COLUMN magic INTEGER NOT NULL DEFAULT 0",
        "position_id": "ALTER TABLE trade_learning_round_trips ADD COLUMN position_id INTEGER NOT NULL DEFAULT 0",
        "symbol": "ALTER TABLE trade_learning_round_trips ADD COLUMN symbol TEXT NOT NULL DEFAULT ''",
        "direction": "ALTER TABLE trade_learning_round_trips ADD COLUMN direction TEXT NOT NULL DEFAULT ''",
        "volume": "ALTER TABLE trade_learning_round_trips ADD COLUMN volume REAL NOT NULL DEFAULT 0",
        "open_time": "ALTER TABLE trade_learning_round_trips ADD COLUMN open_time TEXT NOT NULL DEFAULT ''",
        "close_time": "ALTER TABLE trade_learning_round_trips ADD COLUMN close_time TEXT NOT NULL DEFAULT ''",
        "open_day": "ALTER TABLE trade_learning_round_trips ADD COLUMN open_day TEXT NOT NULL DEFAULT ''",
        "close_day": "ALTER TABLE trade_learning_round_trips ADD COLUMN close_day TEXT NOT NULL DEFAULT ''",
        "open_price": "ALTER TABLE trade_learning_round_trips ADD COLUMN open_price REAL",
        "close_price": "ALTER TABLE trade_learning_round_trips ADD COLUMN close_price REAL",
        "profit": "ALTER TABLE trade_learning_round_trips ADD COLUMN profit REAL NOT NULL DEFAULT 0",
        "commission": "ALTER TABLE trade_learning_round_trips ADD COLUMN commission REAL NOT NULL DEFAULT 0",
        "swap": "ALTER TABLE trade_learning_round_trips ADD COLUMN swap REAL NOT NULL DEFAULT 0",
        "cost_amount": "ALTER TABLE trade_learning_round_trips ADD COLUMN cost_amount REAL NOT NULL DEFAULT 0",
        "gross_before_cost": "ALTER TABLE trade_learning_round_trips ADD COLUMN gross_before_cost REAL NOT NULL DEFAULT 0",
        "closed": "ALTER TABLE trade_learning_round_trips ADD COLUMN closed INTEGER NOT NULL DEFAULT 0",
        "entry_ticket": "ALTER TABLE trade_learning_round_trips ADD COLUMN entry_ticket INTEGER NOT NULL DEFAULT 0",
        "entry_order": "ALTER TABLE trade_learning_round_trips ADD COLUMN entry_order INTEGER NOT NULL DEFAULT 0",
        "exit_ticket": "ALTER TABLE trade_learning_round_trips ADD COLUMN exit_ticket INTEGER NOT NULL DEFAULT 0",
        "exit_order": "ALTER TABLE trade_learning_round_trips ADD COLUMN exit_order INTEGER NOT NULL DEFAULT 0",
        "entry_comment": "ALTER TABLE trade_learning_round_trips ADD COLUMN entry_comment TEXT NOT NULL DEFAULT ''",
        "exit_comment": "ALTER TABLE trade_learning_round_trips ADD COLUMN exit_comment TEXT NOT NULL DEFAULT ''",
        "setup": "ALTER TABLE trade_learning_round_trips ADD COLUMN setup TEXT NOT NULL DEFAULT ''",
        "strategy_mode": "ALTER TABLE trade_learning_round_trips ADD COLUMN strategy_mode TEXT NOT NULL DEFAULT ''",
        "timeframe": "ALTER TABLE trade_learning_round_trips ADD COLUMN timeframe TEXT NOT NULL DEFAULT ''",
        "spread_points": "ALTER TABLE trade_learning_round_trips ADD COLUMN spread_points REAL",
        "slippage_points": "ALTER TABLE trade_learning_round_trips ADD COLUMN slippage_points REAL",
        "intended_price": "ALTER TABLE trade_learning_round_trips ADD COLUMN intended_price REAL",
        "executed_price": "ALTER TABLE trade_learning_round_trips ADD COLUMN executed_price REAL",
        "stop_price": "ALTER TABLE trade_learning_round_trips ADD COLUMN stop_price REAL",
        "target_price": "ALTER TABLE trade_learning_round_trips ADD COLUMN target_price REAL",
        "control_version": "ALTER TABLE trade_learning_round_trips ADD COLUMN control_version INTEGER",
        "event_phase": "ALTER TABLE trade_learning_round_trips ADD COLUMN event_phase INTEGER",
        "minutes_to_session_end": "ALTER TABLE trade_learning_round_trips ADD COLUMN minutes_to_session_end REAL",
        "exit_reason": "ALTER TABLE trade_learning_round_trips ADD COLUMN exit_reason TEXT NOT NULL DEFAULT ''",
        "duration_minutes": "ALTER TABLE trade_learning_round_trips ADD COLUMN duration_minutes REAL",
        "open_hour": "ALTER TABLE trade_learning_round_trips ADD COLUMN open_hour INTEGER",
        "close_hour": "ALTER TABLE trade_learning_round_trips ADD COLUMN close_hour INTEGER",
        "open_weekday": "ALTER TABLE trade_learning_round_trips ADD COLUMN open_weekday INTEGER",
        "close_weekday": "ALTER TABLE trade_learning_round_trips ADD COLUMN close_weekday INTEGER",
        "attribution": "ALTER TABLE trade_learning_round_trips ADD COLUMN attribution TEXT NOT NULL DEFAULT ''",
        "market_context": "ALTER TABLE trade_learning_round_trips ADD COLUMN market_context TEXT NOT NULL DEFAULT '{}'",
        "ai_decision_id": "ALTER TABLE trade_learning_round_trips ADD COLUMN ai_decision_id INTEGER",
        "shadow_prediction_id": "ALTER TABLE trade_learning_round_trips ADD COLUMN shadow_prediction_id INTEGER",
        "mfe_price": "ALTER TABLE trade_learning_round_trips ADD COLUMN mfe_price REAL",
        "mae_price": "ALTER TABLE trade_learning_round_trips ADD COLUMN mae_price REAL",
        "mfe_atr": "ALTER TABLE trade_learning_round_trips ADD COLUMN mfe_atr REAL",
        "mae_atr": "ALTER TABLE trade_learning_round_trips ADD COLUMN mae_atr REAL",
        "excursion_bars": "ALTER TABLE trade_learning_round_trips ADD COLUMN excursion_bars INTEGER NOT NULL DEFAULT 0",
        "outcome_category": "ALTER TABLE trade_learning_round_trips ADD COLUMN outcome_category TEXT NOT NULL DEFAULT ''",
        "attribution_confidence": "ALTER TABLE trade_learning_round_trips ADD COLUMN attribution_confidence TEXT NOT NULL DEFAULT 'low'",
        "attribution_reason": "ALTER TABLE trade_learning_round_trips ADD COLUMN attribution_reason TEXT NOT NULL DEFAULT ''",
        "payload": "ALTER TABLE trade_learning_round_trips ADD COLUMN payload TEXT NOT NULL DEFAULT '{}'",
        "created_at": "ALTER TABLE trade_learning_round_trips ADD COLUMN created_at TEXT NOT NULL DEFAULT ''",
        "updated_at": "ALTER TABLE trade_learning_round_trips ADD COLUMN updated_at TEXT NOT NULL DEFAULT ''",
    }
    if learning_columns:
        for column, statement in learning_migrations.items():
            if column not in learning_columns:
                conn.execute(statement)
        conn.execute("UPDATE trade_learning_round_trips SET created_at=CURRENT_TIMESTAMP WHERE created_at=''")
        conn.execute("UPDATE trade_learning_round_trips SET updated_at=CURRENT_TIMESTAMP WHERE updated_at=''")


def init_db() -> None:
    with closing(connect()) as conn:
        migrate_trade_learning_round_trips(conn)
        conn.executescript(SCHEMA)
        migrate_trade_learning_round_trips(conn)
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
        if "autonomy_level" not in bot_columns:
            conn.execute("ALTER TABLE bots ADD COLUMN autonomy_level TEXT NOT NULL DEFAULT 'full-autonomous'")
        if "atr_stop_mult" not in bot_columns:
            conn.execute("ALTER TABLE bots ADD COLUMN atr_stop_mult REAL NOT NULL DEFAULT 0")
        if "atr_target_mult" not in bot_columns:
            conn.execute("ALTER TABLE bots ADD COLUMN atr_target_mult REAL NOT NULL DEFAULT 0")
        if "micro_scalp_ack" not in bot_columns:
            conn.execute("ALTER TABLE bots ADD COLUMN micro_scalp_ack INTEGER NOT NULL DEFAULT 0")
        audit_columns = {row[1] for row in conn.execute("PRAGMA table_info(broker_audit_runs)")}
        if "completed" not in audit_columns:
            conn.execute("ALTER TABLE broker_audit_runs ADD COLUMN completed INTEGER NOT NULL DEFAULT 0")
        if "completion_state" not in audit_columns:
            conn.execute("ALTER TABLE broker_audit_runs ADD COLUMN completion_state TEXT NOT NULL DEFAULT 'unknown'")
        market_columns = {row[1] for row in conn.execute("PRAGMA table_info(market_bars)")}
        market_migrations = [
            ("spread_points", "ALTER TABLE market_bars ADD COLUMN spread_points REAL"),
            ("spread_price", "ALTER TABLE market_bars ADD COLUMN spread_price REAL"),
            ("point_size", "ALTER TABLE market_bars ADD COLUMN point_size REAL"),
            ("spread_provenance", "ALTER TABLE market_bars ADD COLUMN spread_provenance TEXT NOT NULL DEFAULT 'unavailable'"),
            ("broker_server", "ALTER TABLE market_bars ADD COLUMN broker_server TEXT NOT NULL DEFAULT ''"),
            ("broker_company", "ALTER TABLE market_bars ADD COLUMN broker_company TEXT NOT NULL DEFAULT ''"),
            ("account_login", "ALTER TABLE market_bars ADD COLUMN account_login INTEGER NOT NULL DEFAULT 0"),
            ("server_timezone_model", "ALTER TABLE market_bars ADD COLUMN server_timezone_model TEXT NOT NULL DEFAULT ''"),
            ("import_batch", "ALTER TABLE market_bars ADD COLUMN import_batch TEXT NOT NULL DEFAULT ''"),
        ]
        for column, statement in market_migrations:
            if column not in market_columns:
                conn.execute(statement)
        registry_columns = {row[1] for row in conn.execute("PRAGMA table_info(model_registry)")}
        if "artifact_sha256" not in registry_columns:
            conn.execute("ALTER TABLE model_registry ADD COLUMN artifact_sha256 TEXT NOT NULL DEFAULT ''")
        if "replaced_champion_id" not in registry_columns:
            conn.execute("ALTER TABLE model_registry ADD COLUMN replaced_champion_id INTEGER")
        decision_columns = {row[1] for row in conn.execute("PRAGMA table_info(ai_decisions)")}
        decision_migrations = [
            ("provider", "ALTER TABLE ai_decisions ADD COLUMN provider TEXT NOT NULL DEFAULT ''"),
            ("model", "ALTER TABLE ai_decisions ADD COLUMN model TEXT NOT NULL DEFAULT ''"),
            ("fallback", "ALTER TABLE ai_decisions ADD COLUMN fallback INTEGER NOT NULL DEFAULT 0"),
            ("prediction_target", "ALTER TABLE ai_decisions ADD COLUMN prediction_target TEXT NOT NULL DEFAULT ''"),
            ("prediction_horizon_bars", "ALTER TABLE ai_decisions ADD COLUMN prediction_horizon_bars INTEGER"),
            ("reference_price", "ALTER TABLE ai_decisions ADD COLUMN reference_price REAL"),
            ("reference_bar_timestamp", "ALTER TABLE ai_decisions ADD COLUMN reference_bar_timestamp TEXT NOT NULL DEFAULT ''"),
            ("reference_source", "ALTER TABLE ai_decisions ADD COLUMN reference_source TEXT NOT NULL DEFAULT ''"),
            ("feature_version", "ALTER TABLE ai_decisions ADD COLUMN feature_version TEXT NOT NULL DEFAULT ''"),
            ("execution_owner", "ALTER TABLE ai_decisions ADD COLUMN execution_owner TEXT NOT NULL DEFAULT ''"),
            ("expected_round_trip_cost_pct", "ALTER TABLE ai_decisions ADD COLUMN expected_round_trip_cost_pct REAL"),
            ("applied", "ALTER TABLE ai_decisions ADD COLUMN applied INTEGER NOT NULL DEFAULT 0"),
            ("control_version", "ALTER TABLE ai_decisions ADD COLUMN control_version INTEGER"),
            ("outcome_return_pct", "ALTER TABLE ai_decisions ADD COLUMN outcome_return_pct REAL"),
            ("outcome_direction_correct", "ALTER TABLE ai_decisions ADD COLUMN outcome_direction_correct INTEGER"),
            ("outcome_horizon_bars", "ALTER TABLE ai_decisions ADD COLUMN outcome_horizon_bars INTEGER"),
            ("outcome_reference_price", "ALTER TABLE ai_decisions ADD COLUMN outcome_reference_price REAL"),
            ("outcome_cost_adjusted_return_pct", "ALTER TABLE ai_decisions ADD COLUMN outcome_cost_adjusted_return_pct REAL"),
            ("outcome_cost_exceeded", "ALTER TABLE ai_decisions ADD COLUMN outcome_cost_exceeded INTEGER"),
            ("outcome_evaluated_at", "ALTER TABLE ai_decisions ADD COLUMN outcome_evaluated_at TEXT"),
        ]
        for column, statement in decision_migrations:
            if column not in decision_columns:
                conn.execute(statement)
        scalp_columns = {row[1] for row in conn.execute("PRAGMA table_info(scalp_shadow_predictions)")}
        scalp_migrations = [
            ("raw_probability_long", "ALTER TABLE scalp_shadow_predictions ADD COLUMN raw_probability_long REAL"),
            ("raw_probability_short", "ALTER TABLE scalp_shadow_predictions ADD COLUMN raw_probability_short REAL"),
            ("calibration_method", "ALTER TABLE scalp_shadow_predictions ADD COLUMN calibration_method TEXT NOT NULL DEFAULT ''"),
            ("label_version", "ALTER TABLE scalp_shadow_predictions ADD COLUMN label_version TEXT NOT NULL DEFAULT ''"),
            ("outcome_hit", "ALTER TABLE scalp_shadow_predictions ADD COLUMN outcome_hit TEXT NOT NULL DEFAULT ''"),
            ("outcome_bars_held", "ALTER TABLE scalp_shadow_predictions ADD COLUMN outcome_bars_held INTEGER"),
            ("outcome_net_r", "ALTER TABLE scalp_shadow_predictions ADD COLUMN outcome_net_r REAL"),
            ("outcome_gross_r", "ALTER TABLE scalp_shadow_predictions ADD COLUMN outcome_gross_r REAL"),
            ("outcome_type", "ALTER TABLE scalp_shadow_predictions ADD COLUMN outcome_type TEXT NOT NULL DEFAULT ''"),
            ("outcome_evaluated_at", "ALTER TABLE scalp_shadow_predictions ADD COLUMN outcome_evaluated_at TEXT"),
        ]
        for column, statement in scalp_migrations:
            if column not in scalp_columns:
                conn.execute(statement)
        conn.executescript(
            """
            CREATE TRIGGER IF NOT EXISTS prevent_ai_decision_cascade_delete
            BEFORE DELETE ON bots
            WHEN EXISTS(SELECT 1 FROM ai_decisions WHERE bot_id=OLD.id)
            BEGIN
                SELECT RAISE(ABORT, 'cannot delete a bot with immutable AI decision history');
            END;
            """
        )
        chat_action_columns = {row[1] for row in conn.execute("PRAGMA table_info(chat_actions)")}
        if chat_action_columns and "message_id" not in chat_action_columns:
            conn.execute("ALTER TABLE chat_actions ADD COLUMN message_id INTEGER NOT NULL DEFAULT 0")
        tester_trip_columns = {row[1] for row in conn.execute("PRAGMA table_info(tester_round_trips)")}
        tester_trip_migrations = [
            ("timeframe", "ALTER TABLE tester_round_trips ADD COLUMN timeframe TEXT NOT NULL DEFAULT ''"),
            ("intended_price", "ALTER TABLE tester_round_trips ADD COLUMN intended_price REAL"),
            ("executed_price", "ALTER TABLE tester_round_trips ADD COLUMN executed_price REAL"),
            ("stop_price", "ALTER TABLE tester_round_trips ADD COLUMN stop_price REAL"),
            ("target_price", "ALTER TABLE tester_round_trips ADD COLUMN target_price REAL"),
        ]
        for column, statement in tester_trip_migrations:
            if tester_trip_columns and column not in tester_trip_columns:
                conn.execute(statement)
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
