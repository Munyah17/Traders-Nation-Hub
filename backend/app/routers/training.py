import json
import threading
import uuid
from datetime import date, datetime, timezone
from importlib import metadata as package_metadata

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ..db import execute, row, rows
from ..services.market_data import DATA_SOURCE_CATALOG, calendar_coverage, dataset_coverage, ingest_training_pack, macro_coverage
from ..services.training_pipeline import build_feature_frame, predict_latest, train_model
from ..services.scalp_training import BarrierSpec, ScalpCostModel, train_scalp_model

router = APIRouter(prefix="/api/training", tags=["training"])

JOBS: dict[str, dict] = {}
JOBS_LOCK = threading.Lock()
ALLOWED_MARKET_SOURCES = {"yahoo", "biquote", "dukascopy", "stooq"}
ALLOWED_RESEARCH_TIMEFRAMES = {"M1", "M5", "M15", "M30", "H1", "H2", "H4", "H6", "H12", "D1", "D3", "W1", "D14", "D30", "MN1", "MN3", "MN6"}


def validate_research_timeframe(timeframe: str) -> None:
    if timeframe.upper() not in ALLOWED_RESEARCH_TIMEFRAMES:
        raise HTTPException(status_code=400, detail="unsupported research timeframe")


class IngestRequest(BaseModel):
    symbol: str = "XAUUSD"
    timeframe: str = "M15"
    market_sources: list[str] = Field(default_factory=lambda: ["yahoo", "biquote"])
    include_macro: bool = True
    include_calendar: bool = True
    dukascopy_start: date | None = None
    dukascopy_end: date | None = None


class TrainRequest(BaseModel):
    symbol: str = "XAUUSD"
    timeframe: str = "M15"
    source: str = "yahoo"
    horizon_bars: int = 16
    include_macro: bool = True
    include_calendar: bool = True
    min_rows: int = 500


class ScalpTrainRequest(BaseModel):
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


class PredictRequest(BaseModel):
    model_path: str | None = None
    symbol: str | None = None
    timeframe: str | None = None
    source: str | None = None


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def update_job(job_id: str, **changes) -> None:
    with JOBS_LOCK:
        if job_id in JOBS:
            JOBS[job_id].update(changes)


def public_job(job: dict) -> dict:
    return dict(job)


def create_job(kind: str, payload: dict) -> dict:
    job_id = uuid.uuid4().hex[:12]
    job = {
        "id": job_id,
        "kind": kind,
        "status": "queued",
        "created_at": now_iso(),
        "finished_at": None,
        "request": payload,
        "result": None,
        "error": "",
    }
    with JOBS_LOCK:
        JOBS[job_id] = job
    return job


def run_ingest_job(job_id: str, payload: IngestRequest) -> None:
    update_job(job_id, status="running")
    try:
        result = ingest_training_pack(
            symbol=payload.symbol.upper(),
            timeframe=payload.timeframe.upper(),
            market_sources=payload.market_sources,
            include_macro=payload.include_macro,
            include_calendar=payload.include_calendar,
            dukascopy_start=payload.dukascopy_start,
            dukascopy_end=payload.dukascopy_end,
        )
        status = "completed" if result["totals"]["errors"] == 0 else "completed-with-warnings"
        update_job(job_id, status=status, result=result, finished_at=now_iso())
    except Exception as exc:
        update_job(job_id, status="failed", error=str(exc)[:2000], finished_at=now_iso())


def run_train_job(job_id: str, payload: TrainRequest) -> None:
    update_job(job_id, status="running")
    execute("UPDATE training_runs SET status=? WHERE job_id=?", ("running", job_id))
    try:
        result = train_model(
            symbol=payload.symbol.upper(),
            timeframe=payload.timeframe.upper(),
            source=payload.source,
            horizon_bars=payload.horizon_bars,
            include_macro=payload.include_macro,
            include_calendar=payload.include_calendar,
            min_rows=payload.min_rows,
        )
        execute(
            """
            UPDATE training_runs
            SET status=?,rows_total=?,rows_train=?,rows_test=?,data_start=?,data_end=?,metrics=?,config=?,model_path=?,error='',completed_at=CURRENT_TIMESTAMP
            WHERE job_id=?
            """,
            (
                "completed", result["rows_total"], result["rows_train"], result["rows_test"],
                result["data_start"], result["data_end"], json.dumps(result["metrics"]), json.dumps(result["config"]),
                result["model_path"], job_id,
            ),
        )
        update_job(job_id, status="completed", result={"model_path": result["model_path"], "metrics": result["metrics"]}, finished_at=now_iso())
    except Exception as exc:
        message = str(exc)[:2000]
        execute(
            "UPDATE training_runs SET status=?,error=?,completed_at=CURRENT_TIMESTAMP WHERE job_id=?",
            ("failed", message, job_id),
        )
        update_job(job_id, status="failed", error=message, finished_at=now_iso())


def validate_ingest(payload: IngestRequest) -> None:
    validate_research_timeframe(payload.timeframe)
    if not payload.symbol.strip():
        raise HTTPException(status_code=400, detail="symbol is required")
    unknown = [source for source in payload.market_sources if source not in ALLOWED_MARKET_SOURCES]
    if unknown:
        raise HTTPException(status_code=400, detail=f"unsupported market sources: {', '.join(unknown)}")
    if payload.dukascopy_start and payload.dukascopy_end and payload.dukascopy_end < payload.dukascopy_start:
        raise HTTPException(status_code=400, detail="dukascopy_end must not precede dukascopy_start")


def validate_train(payload: TrainRequest) -> None:
    validate_research_timeframe(payload.timeframe)
    if payload.source not in ALLOWED_MARKET_SOURCES:
        raise HTTPException(status_code=400, detail="source must be one of yahoo, biquote, dukascopy, stooq")
    if not 4 <= payload.horizon_bars <= 256:
        raise HTTPException(status_code=400, detail="horizon_bars must be between 4 and 256")
    if not 240 <= payload.min_rows <= 100000:
        raise HTTPException(status_code=400, detail="min_rows must be between 240 and 100000")


def public_run(item: dict) -> dict:
    result = dict(item)
    for field in ("metrics", "config"):
        try:
            result[field] = json.loads(result.get(field) or "{}")
        except ValueError:
            result[field] = {}
    return result


@router.get("/sources")
def training_sources() -> dict:
    return {
        "sources": DATA_SOURCE_CATALOG,
        "research_timeframes": sorted(ALLOWED_RESEARCH_TIMEFRAMES),
        "execution_note": "MT5 execution supports native chart periods only; D3/D14/D30/MN3/MN6 are research aggregations or holding-horizon labels, not native EA chart timeframes.",
        "boundary": "Free public data differs from broker execution data. Use it for research and feature discovery, then validate on terminal/broker data before trading.",
    }


@router.get("/coverage")
def training_coverage() -> dict:
    return {
        "market_bars": dataset_coverage(),
        "macro_series": macro_coverage(),
        "economic_events": calendar_coverage(),
    }


@router.get("/status")
def training_status() -> dict:
    packages = {}
    for package in ("pandas", "numpy", "scikit-learn", "joblib", "TA-Lib", "requests"):
        try:
            packages[package] = package_metadata.version(package)
        except package_metadata.PackageNotFoundError:
            packages[package] = None
    latest = row("SELECT * FROM training_runs ORDER BY id DESC LIMIT 1")
    return {
        "packages": packages,
        "coverage": training_coverage(),
        "latest_run": public_run(latest) if latest else None,
        "active_jobs": list_jobs(),
        "validation_policy": "Walk-forward evaluation with a horizon-sized gap; no live-trading claim is made from research metrics alone.",
    }


@router.post("/ingest", status_code=202)
def ingest_data(payload: IngestRequest) -> dict:
    validate_ingest(payload)
    job = create_job("ingest", payload.model_dump(mode="json"))
    thread = threading.Thread(target=run_ingest_job, args=(job["id"], payload), daemon=True)
    thread.start()
    return public_job(job)


def run_scalp_train_job(job_id: str, payload: ScalpTrainRequest) -> None:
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


@router.post("/train", status_code=202)
def train(payload: TrainRequest) -> dict:
    validate_train(payload)
    job = create_job("train", payload.model_dump(mode="json"))
    execute(
        """
        INSERT INTO training_runs(job_id,status,symbol,timeframe,source,horizon_bars,config)
        VALUES(?,?,?,?,?,?,?)
        """,
        (
            job["id"], "queued", payload.symbol.upper(), payload.timeframe.upper(), payload.source,
            payload.horizon_bars, json.dumps(payload.model_dump(mode="json")),
        ),
    )
    thread = threading.Thread(target=run_train_job, args=(job["id"], payload), daemon=True)
    thread.start()
    return public_job(job)


@router.post("/predict")
def predict(payload: PredictRequest) -> dict:
    try:
        return predict_latest(
            model_path=payload.model_path,
            symbol=payload.symbol,
            timeframe=payload.timeframe,
            source=payload.source,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/jobs")
def list_jobs() -> list[dict]:
    with JOBS_LOCK:
        return [public_job(job) for job in sorted(JOBS.values(), key=lambda item: item["created_at"], reverse=True)]


@router.get("/jobs/{job_id}")
def get_job(job_id: str) -> dict:
    with JOBS_LOCK:
        job = JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="training job not found")
    return public_job(job)


@router.get("/runs")
def list_runs(limit: int = 20) -> list[dict]:
    limit = max(1, min(100, limit))
    return [public_run(item) for item in rows("SELECT * FROM training_runs ORDER BY id DESC LIMIT ?", (limit,))]


@router.get("/models")
def list_models(limit: int = 20) -> list[dict]:
    limit = max(1, min(100, limit))
    return [
        public_run(item)
        for item in rows(
            "SELECT * FROM training_runs WHERE status='completed' AND model_path!='' ORDER BY id DESC LIMIT ?",
            (limit,),
        )
    ]
