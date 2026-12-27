import io

path = "backend/app/routers/training.py"
src = io.open(path, encoding="utf-8").read()

def sub(old, new):
    global src
    assert src.count(old) == 1, f"pattern not unique/found ({src.count(old)}): {old[:80]!r}"
    src = src.replace(old, new, 1)

sub(
'''from ..services.training_pipeline import predict_latest, train_model''',
'''from ..services.training_pipeline import build_feature_frame, predict_latest, train_model
from ..services.scalp_training import BarrierSpec, ScalpCostModel, train_scalp_model''')

sub(
'''class PredictRequest(BaseModel):''',
'''class ScalpTrainRequest(BaseModel):
    symbol: str = "XAUUSD"
    timeframe: str = "M5"
    source: str = "dukascopy"
    stop_atr_mult: float = Field(default=0.7, gt=0.05, le=5.0)
    target_atr_mult: float = Field(default=0.8, gt=0.05, le=5.0)
    max_bars: int = Field(default=12, ge=1, le=200)
    spread: float = Field(default=0.30, ge=0.0)
    slippage_price: float = Field(default=0.05, ge=0.0)
    commission_per_lot: float = Field(default=7.0, ge=0.0)
    contract_size: float = Field(default=100.0, gt=0)
    quote_to_account_rate: float = Field(default=1.0, gt=0)
    risk_per_trade_currency: float = Field(default=1.0, gt=0)
    include_macro: bool = True
    include_calendar: bool = True
    n_splits: int = Field(default=5, ge=2, le=10)
    min_train: int = Field(default=1500, ge=300)
    test_size: int = Field(default=500, ge=100)


class PredictRequest(BaseModel):''')

sub(
'''@router.post("/train", status_code=202)''',
'''def run_scalp_train_job(job_id: str, payload: ScalpTrainRequest) -> None:
    update_job(job_id, status="running")
    execute("UPDATE training_runs SET status=? WHERE job_id=?", ("running", job_id))
    try:
        frame, feature_columns = build_feature_frame(
            symbol=payload.symbol.upper(),
            timeframe=payload.timeframe.upper(),
            source=payload.source,
            include_macro=payload.include_macro,
            include_calendar=payload.include_calendar,
        )
        atr = frame["atr_14"].dropna()
        if len(atr) < 100:
            raise RuntimeError("insufficient ATR history to scale scalp barriers")
        #--- barriers scale with the median volatility regime, mirroring how the EA's
        #--- micro-scalp mode derives stops from live ATR
        atr_reference = float(atr.median())
        barriers = BarrierSpec(
            stop_distance=atr_reference * payload.stop_atr_mult,
            target_distance=atr_reference * payload.target_atr_mult,
            max_bars=payload.max_bars,
        )
        cost = ScalpCostModel(
            spread=payload.spread,
            slippage_price=payload.slippage_price,
            commission_per_lot=payload.commission_per_lot,
            contract_size=payload.contract_size,
            quote_to_account_rate=payload.quote_to_account_rate,
        )
        result = train_scalp_model(
            frame, feature_columns,
            barriers=barriers, cost=cost,
            risk_per_trade_currency=payload.risk_per_trade_currency,
            n_splits=payload.n_splits,
            min_train=payload.min_train,
            test_size=payload.test_size,
        )
        result["atr_reference"] = atr_reference
        metrics_json = json.dumps(result)
        config = payload.model_dump(mode="json")
        execute(
            """
            UPDATE training_runs
            SET status=?,rows_total=?,rows_train=?,rows_test=?,data_start=?,data_end=?,metrics=?,config=?,model_path='',error='',completed_at=CURRENT_TIMESTAMP
            WHERE job_id=?
            """,
            (
                "completed", len(frame), result["folds"][-1]["train_rows"] if result["folds"] else 0,
                result["out_of_sample"]["oos_sample_size"],
                str(frame["timestamp"].iloc[0]), str(frame["timestamp"].iloc[-1]),
                metrics_json, json.dumps(config), job_id,
            ),
        )
        update_job(job_id, status="completed", result=result, finished_at=now_iso())
    except Exception as exc:
        message = str(exc)[:2000]
        execute(
            "UPDATE training_runs SET status=?,error=?,completed_at=CURRENT_TIMESTAMP WHERE job_id=?",
            ("failed", message, job_id),
        )
        update_job(job_id, status="failed", error=message, finished_at=now_iso())


@router.post("/scalp-train", status_code=202)
def scalp_train(payload: ScalpTrainRequest) -> dict:
    validate_research_timeframe(payload.timeframe)
    if payload.source not in ALLOWED_MARKET_SOURCES:
        raise HTTPException(status_code=400, detail="unsupported market data source")
    job = create_job("scalp-train", payload.model_dump(mode="json"))
    execute(
        """
        INSERT INTO training_runs(job_id,status,symbol,timeframe,source,horizon_bars,config)
        VALUES(?,?,?,?,?,?,?)
        """,
        (
            job["id"], "queued", payload.symbol.upper(), payload.timeframe.upper(), payload.source,
            payload.max_bars, json.dumps({"kind": "scalp-train", **payload.model_dump(mode="json")}),
        ),
    )
    thread = threading.Thread(target=run_scalp_train_job, args=(job["id"], payload), daemon=True)
    thread.start()
    return public_job(job)


@router.post("/train", status_code=202)''')

io.open(path, "w", encoding="utf-8").write(src)
print("scalp-train endpoint added")
