from pydantic import BaseModel, Field


class AccountIn(BaseModel):
    label: str
    login: str
    server: str
    environment: str = "demo"
    broker_type: str = "auto"
    terminal_label: str = "primary"
    terminal_path: str = ""
    data_path: str = ""
    mcp_url: str = "http://127.0.0.1:22346/mcp"
    mcp_api_key: str = ""
    password: str = ""
    autostart: bool = False
    notes: str = ""


class AccountPatch(BaseModel):
    label: str | None = None
    login: str | None = None
    server: str | None = None
    environment: str | None = None
    broker_type: str | None = None
    terminal_label: str | None = None
    terminal_path: str | None = None
    data_path: str | None = None
    mcp_url: str | None = None
    mcp_api_key: str | None = None
    password: str | None = None
    status: str | None = None
    autostart: bool | None = None
    notes: str | None = None


class BotIn(BaseModel):
    account_id: int | None = None
    name: str
    symbols: list[str] = Field(default_factory=lambda: ["XAUUSD"])
    timeframe: str = "M15"
    strategy_mode: str = "adaptive"
    holding_horizon: str | None = None
    ai_enabled: bool = True
    autonomy_level: str = "guarded-autonomous"
    max_risk_percent: float = 0.5
    max_daily_loss_percent: float = 2.0
    max_drawdown_percent: float = 6.0
    float_shield_percent: float = 1.5
    atr_stop_mult: float = 0.0
    atr_target_mult: float = 0.0
    micro_scalp_ack: bool = False
    max_positions: int = 2
    max_spread_points: int = 350
    max_position_hold_hours: int = 4320
    volatile_events_enabled: bool = False
    volatile_event_risk_percent: float = 2.0
    volatile_event_max_spread_points: int = 250
    volatile_event_max_positions: int = 1
    magic: int | None = None


class BotPatch(BaseModel):
    account_id: int | None = None
    name: str | None = None
    symbols: list[str] | None = None
    timeframe: str | None = None
    strategy_mode: str | None = None
    holding_horizon: str | None = None
    status: str | None = None
    ai_enabled: bool | None = None
    autonomy_level: str | None = None
    max_risk_percent: float | None = None
    max_daily_loss_percent: float | None = None
    max_drawdown_percent: float | None = None
    float_shield_percent: float | None = None
    atr_stop_mult: float | None = None
    atr_target_mult: float | None = None
    micro_scalp_ack: bool | None = None
    max_positions: int | None = None
    max_spread_points: int | None = None
    max_position_hold_hours: int | None = None
    volatile_events_enabled: bool | None = None
    volatile_event_risk_percent: float | None = None
    volatile_event_max_spread_points: int | None = None
    volatile_event_max_positions: int | None = None
    magic: int | None = None


class AnalyzeRequest(BaseModel):
    bot_id: int | None = None
    symbol: str = "XAUUSD"
    timeframe: str = "M15"
    context: str = ""
    apply: bool = False
    autonomy_level: str | None = None


class ControlWrite(BaseModel):
    bot_id: int
    enabled: bool
    kill_switch: bool = False
    risk_multiplier: float = 1.0
    news_block: bool = False
    max_positions: int = 2
    ai_bias: str = "neutral"
    symbols: list[str] = Field(default_factory=lambda: ["XAUUSD"])
