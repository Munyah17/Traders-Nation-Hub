import hashlib
import json
import re
import statistics
import threading
import uuid
from datetime import date, datetime, timezone
from importlib import metadata as package_metadata

import joblib
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ..db import execute, row, rows
from ..services.control_plane import CONTROL_FILE_NAME, bot_files_root, control_path, effective_atr_multipliers, normalize_autonomy_level
from ..services.knowledge_base import ingest_file_material, ingest_link_material, ingest_text_material, knowledge_summary, list_knowledge_items
from ..services.market_data import DATA_SOURCE_CATALOG, calendar_coverage, dataset_coverage, ingest_training_pack, macro_coverage, normalize_symbol_for_storage
from ..services.model_governance import (
    backfill_model_registry,
    build_dataset_manifest,
    feature_columns_hash,
    frame_data_hash,
    list_model_registry,
    register_model_artifact,
    register_training_dataset,
    registry_summary,
    review_model_artifact,
    sha256_file,
    source_lineage,
)
from ..services.mt5_bars import import_mt5_bars
from ..services.outcome_learning import build_outcome_learning_report_cached, snapshot_outcome_learning_evidence
from ..services.training_pipeline import MODEL_DIR, build_feature_frame, jsonable, predict_latest, timeframe_minutes, train_model
from ..services.scalp_training import (
    CALIBRATION_METHOD_V2,
    DynamicBarrierSpec,
    ScalpCostModel,
    evaluate_scalp_models_v2,
    fit_final_scalp_models_v2,
    scalp_model_spec,
    train_scalp_model_v2,
)
from ..services.scalp_shadow import evaluate_pending_scalp_shadow, latest_shadow_predictions, refresh_scalp_shadow
from ..services.spread_quality import build_spread_quality_report
from ..services.simulator_validation import validate_ea_management_simulator
from ..services.tester_evidence import import_tester_report, latest_tester_run_id, tester_runs, validate_tester_run

router = APIRouter(prefix="/api/training", tags=["training"])

JOBS: dict[str, dict] = {}
JOBS_LOCK = threading.Lock()
ALLOWED_INGEST_SOURCES = {"yahoo", "biquote", "dukascopy", "stooq", "mt5"}
ALLOWED_TRAINING_SOURCES = ALLOWED_INGEST_SOURCES | {"user"}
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
    spread_stress: float = Field(default=0.0, ge=0.0)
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
    holdout_bars: int = Field(default=0, ge=0, le=50000)
    use_bot_execution_config: bool = False


class PredictRequest(BaseModel):
    model_path: str | None = None
    symbol: str | None = None
    timeframe: str | None = None
    source: str | None = None


class ModelReviewRequest(BaseModel):
    action: str = Field(min_length=1, max_length=80)
    reason: str = Field(default="", max_length=500)


class TesterEvidenceImportRequest(BaseModel):
    report_path: str = Field(min_length=1, max_length=1000)
    telemetry_path: str = Field(default="", max_length=1000)
    server_tz_model: str = Field(default="eu-dst", max_length=30)


class KnowledgeContextRequest(BaseModel):
    title: str = Field(default="", max_length=180)
    data_role: str = "auto"
    symbol: str = "XAUUSD"
    timeframe: str = "M15"
    series_id: str = Field(default="", max_length=80)


class KnowledgeTextRequest(KnowledgeContextRequest):
    content: str = Field(min_length=1, max_length=8_388_608)


class KnowledgeFileRequest(KnowledgeContextRequest):
    filename: str = Field(min_length=1, max_length=180)
    mime_type: str = Field(default="", max_length=120)
    content_base64: str = Field(min_length=4, max_length=11_184_656)


class KnowledgeLinkRequest(KnowledgeContextRequest):
    url: str = Field(min_length=8, max_length=1000)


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


def merge_ingest_results(target: dict, addition: dict) -> None:
    for key, value in addition.get("totals", {}).items():
        target["totals"][key] = target["totals"].get(key, 0) + value
    target["results"].extend(addition.get("results", []))


def run_ingest_job(job_id: str, payload: IngestRequest) -> None:
    update_job(job_id, status="running")
    try:
        combined = {"totals": {"market_bars": 0, "macro_observations": 0, "economic_events": 0, "errors": 0}, "results": []}
        requested_sources = list(payload.market_sources)
        public_sources = [source for source in requested_sources if source != "mt5"]
        if "mt5" in requested_sources:
            try:
                mt5_result = import_mt5_bars()
                combined["totals"]["market_bars"] += mt5_result["inserted"]
                combined["totals"]["errors"] += len(mt5_result.get("errors", []))
                combined["results"].append({
                    "source": "mt5",
                    "ok": not mt5_result.get("errors"),
                    "received": mt5_result["rows_parsed"],
                    "inserted": mt5_result["inserted"],
                    "files": mt5_result["imported_files"],
                    "timezone_note": mt5_result["timezone_note"],
                })
            except Exception as exc:
                combined["totals"]["errors"] += 1
                combined["results"].append({"source": "mt5", "ok": False, "error": str(exc)[:500]})
        public_result = ingest_training_pack(
            symbol=normalize_symbol_for_storage(payload.symbol),
            timeframe=payload.timeframe.upper(),
            market_sources=public_sources,
            include_macro=payload.include_macro,
            include_calendar=payload.include_calendar,
            dukascopy_start=payload.dukascopy_start,
            dukascopy_end=payload.dukascopy_end,
        )
        merge_ingest_results(combined, public_result)
        status = "completed" if combined["totals"]["errors"] == 0 else "completed-with-warnings"
        update_job(job_id, status=status, result=combined, finished_at=now_iso())
    except Exception as exc:
        update_job(job_id, status="failed", error=str(exc)[:2000], finished_at=now_iso())


def run_train_job(job_id: str, payload: TrainRequest) -> None:
    update_job(job_id, status="running")
    execute("UPDATE training_runs SET status=? WHERE job_id=?", ("running", job_id))
    try:
        result = train_model(
            symbol=normalize_symbol_for_storage(payload.symbol),
            timeframe=payload.timeframe.upper(),
            source=payload.source,
            horizon_bars=payload.horizon_bars,
            include_macro=payload.include_macro,
            include_calendar=payload.include_calendar,
            min_rows=payload.min_rows,
        )
        governance = {}
        try:
            dataset_fingerprint = register_training_dataset(result["dataset_manifest"])
            registry_id = register_model_artifact(
                job_id=job_id,
                artifact_type="directional_research",
                model_path=result["model_path"],
                symbol=payload.symbol,
                timeframe=payload.timeframe,
                source=payload.source,
                validation_edge=False,
                validation_summary={
                    "validation_edge": False,
                    "walk_forward_aggregate": (result["metrics"].get("walk_forward") or {}).get("aggregate") or {},
                    "warning": result["metrics"].get("interpretation_warning") or "",
                },
                dataset_fingerprint_value=dataset_fingerprint,
                manifest={"dataset_manifest": result["dataset_manifest"], "deployment_boundary": "research artifact only"},
            )
            governance = {"dataset_fingerprint": dataset_fingerprint, "model_registry_id": registry_id, "status": "shadow_candidate"}
        except Exception as exc:
            governance = {"error": f"dataset/model governance registration failed: {str(exc)[:300]}"}
        result["metrics"]["governance"] = governance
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
        update_job(job_id, status="completed", result={"model_path": result["model_path"], "metrics": result["metrics"], "governance": governance}, finished_at=now_iso())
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
    unknown = [source for source in payload.market_sources if source not in ALLOWED_INGEST_SOURCES]
    if unknown:
        raise HTTPException(status_code=400, detail=f"unsupported market sources: {', '.join(unknown)}")
    if payload.dukascopy_start and payload.dukascopy_end and payload.dukascopy_end < payload.dukascopy_start:
        raise HTTPException(status_code=400, detail="dukascopy_end must not precede dukascopy_start")


def validate_train(payload: TrainRequest) -> None:
    validate_research_timeframe(payload.timeframe)
    if payload.source not in ALLOWED_TRAINING_SOURCES:
        raise HTTPException(status_code=400, detail="source must be one of user, yahoo, biquote, dukascopy, stooq, mt5")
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
        "boundary": "The mt5 source uses exported broker bars and is the preferred training source. Yahoo, biquote, Dukascopy, and Stooq remain public/proxy research data and differ from broker execution data. User material becomes a training source only when validated timestamped rows are imported; notes, documents, links, and images otherwise remain reference context rather than statistical training data.",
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
        "continuous_learning_policy": {
            "collection": "continuous outcome, execution, shadow-prediction, and market-context capture",
            "challenger_training": "controlled batch training only after explicit job submission; no naive online updates after individual trades",
            "promotion": "shadow/research governance requires explicit review; no production model auto-promotion is implemented",
            "rollback_or_rejection": "rejected and retired artifacts are excluded from automatic latest-artifact inference",
            "risk_boundary": "learning evidence never relaxes drawdown, catastrophic, break-even, kill-switch, news, or high-impact-event controls",
        },
    }


@router.get("/spread-quality")
def spread_quality_report() -> dict:
    """Read-only spread provenance, distribution, and conservative fallback evidence."""
    return build_spread_quality_report()


@router.get("/ea-management-validation")
def ea_management_validation_report(
    symbol: str | None = None,
    timeframe: str | None = None,
    limit: int = 200,
) -> dict:
    """Validate the bar-only v3 management simulator against realized round trips."""
    return validate_ea_management_simulator(symbol=symbol, timeframe=timeframe, limit=limit)


@router.get("/tester-runs")
def list_tester_evidence_runs(limit: int = 20) -> dict:
    """List immutable imported Strategy Tester evidence runs."""
    return {"items": tester_runs(limit=limit)}


@router.post("/tester-evidence/import", status_code=201)
def import_tester_evidence(payload: TesterEvidenceImportRequest) -> dict:
    """Import a local tester HTML report and optional run-scoped telemetry CSV."""
    if payload.server_tz_model not in {"eu-dst", "us-dst", "fixed"}:
        raise HTTPException(status_code=400, detail="server_tz_model must be eu-dst, us-dst, or fixed")
    try:
        return import_tester_report(
            payload.report_path,
            telemetry_path=payload.telemetry_path or None,
            server_tz_model=payload.server_tz_model,
        )
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/tester-validation")
def tester_validation_report(
    run_id: int | None = None,
    symbol: str | None = None,
    timeframe: str | None = None,
    min_matched: int = 10,
    server_tz_model: str = "eu-dst",
) -> dict:
    """Validate the bar-only v3 simulator against imported Strategy Tester round trips."""
    if server_tz_model not in {"eu-dst", "us-dst", "fixed"}:
        raise HTTPException(status_code=400, detail="server_tz_model must be eu-dst, us-dst, or fixed")
    resolved_run_id = run_id if run_id is not None else latest_tester_run_id(symbol=symbol, timeframe=timeframe)
    if resolved_run_id is None:
        raise HTTPException(status_code=404, detail="no imported tester evidence run found")
    try:
        return validate_tester_run(resolved_run_id, server_tz_model=server_tz_model, min_matched=max(1, min(1000, int(min_matched))))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/outcome-learning")
def outcome_learning_report(
    baseline_min_rows: int = 2012,
    min_realized: int = 20,
    min_shadow: int = 50,
    min_execution_lineage: float = 0.5,
    min_model_lineage: float = 0.5,
) -> dict:
    """Read-only continuous outcome evidence and controlled-challenger readiness gates."""
    return build_outcome_learning_report_cached(
        baseline_min_rows=max(100, min(100000, int(baseline_min_rows))),
        min_realized=max(1, min(1000, int(min_realized))),
        min_shadow=max(1, min(5000, int(min_shadow))),
        min_execution_lineage=max(0.0, min(1.0, float(min_execution_lineage))),
        min_model_lineage=max(0.0, min(1.0, float(min_model_lineage))),
    )


@router.post("/outcome-learning/snapshot", status_code=201)
def outcome_learning_snapshot() -> dict:
    """Register an immutable batch of completed outcome evidence without training anything."""
    return snapshot_outcome_learning_evidence()


@router.post("/ingest", status_code=202)
def ingest_data(payload: IngestRequest) -> dict:
    validate_ingest(payload)
    job = create_job("ingest", payload.model_dump(mode="json"))
    thread = threading.Thread(target=run_ingest_job, args=(job["id"], payload), daemon=True)
    thread.start()
    return public_job(job)


@router.get("/knowledge")
def knowledge_items(limit: int = 50) -> dict:
    return {"items": list_knowledge_items(limit=limit), "summary": knowledge_summary()}


@router.post("/knowledge/text", status_code=201)
def knowledge_add_text(payload: KnowledgeTextRequest) -> dict:
    validate_research_timeframe(payload.timeframe)
    try:
        return ingest_text_material(
            title=payload.title,
            content=payload.content,
            data_role=payload.data_role,
            symbol=payload.symbol,
            timeframe=payload.timeframe,
            series_id=payload.series_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/knowledge/file", status_code=201)
def knowledge_add_file(payload: KnowledgeFileRequest) -> dict:
    validate_research_timeframe(payload.timeframe)
    try:
        return ingest_file_material(
            title=payload.title,
            filename=payload.filename,
            mime_type=payload.mime_type,
            content_base64=payload.content_base64,
            data_role=payload.data_role,
            symbol=payload.symbol,
            timeframe=payload.timeframe,
            series_id=payload.series_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/knowledge/link", status_code=201)
def knowledge_add_link(payload: KnowledgeLinkRequest) -> dict:
    validate_research_timeframe(payload.timeframe)
    try:
        return ingest_link_material(
            title=payload.title,
            url=payload.url,
            data_role=payload.data_role,
            symbol=payload.symbol,
            timeframe=payload.timeframe,
            series_id=payload.series_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def consensus_scalp_thresholds(result: dict) -> dict:
    folds = result.get("folds") or []
    thresholds = {}
    for side in ("long", "short"):
        values = []
        for fold in folds:
            threshold = (fold.get(side) or {}).get("abstention_threshold")
            if threshold is not None:
                values.append(float(threshold))
        required = max(1, int(len(folds) * 0.6 + 0.999)) if folds else 1
        thresholds[side] = float(statistics.median(values)) if len(values) >= required else None
    return thresholds


def spread_stress_positive(stress: dict) -> bool:
    for key, report in (stress or {}).items():
        if key.startswith("spread_") and not key.endswith("_slippage_2x"):
            return bool((report.get("expectancy_r") or 0.0) > 0)
    return False


def scalp_validation_edge(result: dict) -> bool:
    oos = result.get("out_of_sample") or {}
    stress = result.get("stress") or {}
    stress2 = stress.get("2.0x") or {}
    profit_factor = oos.get("profit_factor") or 0.0
    walk_forward_pass = bool(
        not result.get("fragile_edge")
        and len(result.get("folds") or []) >= 3
        and (oos.get("trades") or 0) >= 50
        and profit_factor >= 1.10
        and (oos.get("expectancy_r") or 0.0) > 0
        and (stress2.get("expectancy_r") or 0.0) > 0
        and spread_stress_positive(stress)
    )
    holdout = result.get("holdout")
    if not holdout:
        return False
    holdout_oos = holdout.get("out_of_sample") or {}
    holdout_stress = holdout.get("stress") or {}
    holdout_stress2 = holdout_stress.get("2.0x") or {}
    holdout_pass = bool(
        not holdout.get("fragile_edge")
        and (holdout_oos.get("trades") or 0) >= 30
        and (holdout_oos.get("profit_factor") or 0.0) >= 1.10
        and (holdout_oos.get("expectancy_r") or 0.0) > 0
        and (holdout_stress2.get("expectancy_r") or 0.0) > 0
        and spread_stress_positive(holdout_stress)
    )
    return walk_forward_pass and holdout_pass


def write_scalp_shadow_artifact(
    *,
    payload: ScalpTrainRequest,
    result: dict,
    frame,
    feature_columns: list[str],
    barriers: DynamicBarrierSpec,
    cost: ScalpCostModel,
    execution_contract: dict | None = None,
) -> tuple[str, dict]:
    final_models = fit_final_scalp_models_v2(frame, feature_columns, barriers=barriers, cost=cost)
    validation_edge = scalp_validation_edge(result)
    consensus = consensus_scalp_thresholds(result)
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    created = datetime.now(timezone.utc)
    safe_name = re.sub(
        r"[^A-Za-z0-9_.-]+", "_",
        f"scalp_v2_{payload.symbol}_{payload.timeframe}_{payload.source}_{created.strftime('%Y%m%dT%H%M%SZ')}",
    )
    artifact_path = MODEL_DIR / f"{safe_name}.joblib"
    metadata = {
        "artifact_type": "scalp_shadow",
        "execution_mode": "shadow_only",
        "label_version": barriers.label_version,
        "calibration_method": CALIBRATION_METHOD_V2,
        "symbol": normalize_symbol_for_storage(payload.symbol),
        "timeframe": payload.timeframe.upper(),
        "source": payload.source,
        "feature_columns": feature_columns,
        "feature_hash": feature_columns_hash(feature_columns),
        "model": scalp_model_spec(),
        "include_macro": payload.include_macro,
        "include_calendar": payload.include_calendar,
        "bot_execution_contract": execution_contract or {},
        "barriers": {
            "barrier_type": "dynamic_atr",
            "stop_atr_mult": barriers.stop_atr_mult,
            "target_atr_mult": barriers.target_atr_mult,
            "max_bars": barriers.max_bars,
            "atr_column": barriers.atr_column,
            "entry_timing": barriers.entry_timing,
            "expected_bar_minutes": barriers.expected_bar_minutes,
        },
        "cost_model": {
            "fallback_spread": cost.spread,
            "spread_stress": payload.spread_stress or None,
            "slippage_price_per_side": cost.slippage_price,
            "commission_per_lot": cost.commission_per_lot,
            "contract_size": cost.contract_size,
            "quote_to_account_rate": cost.quote_to_account_rate,
            "round_trip_cost_price_at_fallback_spread": cost.round_trip_cost_price(),
            "spread_provenance_counts": (result.get("cost_model") or {}).get("spread_provenance_counts") or {},
        },
        "validation_edge": validation_edge,
        "consensus_abstention_thresholds": consensus,
        "out_of_sample": result.get("out_of_sample") or {},
        "stress_2x": (result.get("stress") or {}).get("2.0x") or {},
        "holdout": result.get("holdout") or {},
        "folds": len(result.get("folds") or []),
        "created_at": created.isoformat().replace("+00:00", "Z"),
        "training_rows": len(frame),
        "training_start_index": 0,
        "training_end_index_exclusive": len(frame),
        "training_scope": "shadow artifact refit only on the pre-holdout frame when a holdout is reserved; validation evidence comes from walk-forward folds and the same pre-holdout training boundary",
        "data_sha256": frame_data_hash(frame, feature_columns),
        "data_start": frame["timestamp"].iloc[0].isoformat(),
        "data_end": frame["timestamp"].iloc[-1].isoformat(),
        "source_lineage": source_lineage(),
        "warning": "Shadow inference only. v2 labels measure next-open dynamic-ATR fixed-barrier entry quality; they do not fully simulate break-even, trailing, or session-flattening management.",
    }
    joblib.dump({"models": final_models, "metadata": metadata}, artifact_path)
    artifact_hash = sha256_file(artifact_path)
    summary = {
        "model_path": str(artifact_path),
        "artifact_sha256": artifact_hash,
        "label_version": barriers.label_version,
        "validation_edge": validation_edge,
        "consensus_abstention_thresholds": consensus,
        "execution_mode": "shadow_only",
        "bot_id": (execution_contract or {}).get("bot_id"),
        "control_version": (execution_contract or {}).get("control_version"),
    }
    return str(artifact_path), summary


def resolve_scalp_bot_execution_contract(payload: ScalpTrainRequest) -> dict:
    """Resolve the exact deterministic bot/EA entry contract used for artifact lineage.

    The bot stores zero multipliers as "use mode default". Resolution makes the
    effective numbers explicit before labels and governance metadata are created, so
    a shadow artifact is tied to the same barrier configuration the control plane
    writes to the EA.
    """
    requested_symbol = normalize_symbol_for_storage(payload.symbol)
    candidates = []
    for bot in rows("SELECT * FROM bots ORDER BY id"):
        try:
            symbols = json.loads(bot.get("symbols") or "[]")
        except ValueError:
            symbols = []
        if requested_symbol in symbols or str(payload.symbol).strip() in symbols:
            candidates.append(bot)
    if not candidates:
        raise RuntimeError(f"no configured bot trades {requested_symbol}; create/select a bot before using bot execution configuration")
    running = [bot for bot in candidates if bot.get("status") == "running"]
    if len(running) == 1:
        bot = running[0]
    elif len(candidates) == 1:
        bot = candidates[0]
    else:
        choices = ", ".join(f"#{item['id']} {item['name']} ({item.get('status') or 'unknown'})" for item in candidates[:6])
        raise RuntimeError(f"multiple bots trade {requested_symbol}; ambiguous execution contract: {choices}")

    bot_timeframe = str(bot.get("timeframe") or "").upper()
    if bot_timeframe and bot_timeframe != payload.timeframe.upper():
        raise RuntimeError(
            f"bot #{bot['id']} executes on {bot_timeframe}, not {payload.timeframe.upper()}; train a native-timeframe artifact or change the bot contract deliberately"
        )

    stop_mult, target_mult = effective_atr_multipliers(bot)
    payload.stop_atr_mult = stop_mult
    payload.target_atr_mult = target_mult
    minutes = max(1, timeframe_minutes(payload.timeframe))
    hold_hours = max(1, int(bot.get("max_position_hold_hours") or 4320))
    bot_capacity_bars = max(1, int((hold_hours * 60) // minutes))
    payload.max_bars = min(int(payload.max_bars), bot_capacity_bars)

    point_row = row(
        """
        SELECT point_size,spread_price,spread_points FROM market_bars
        WHERE source=? AND symbol=? AND timeframe=? AND point_size IS NOT NULL AND point_size>0
        ORDER BY timestamp DESC LIMIT 1
        """,
        (payload.source, requested_symbol, payload.timeframe.upper()),
    )
    spread_resolution = "manual"
    max_spread_points = int(bot.get("max_spread_points") or 0)
    if point_row and max_spread_points > 0:
        point_size = float(point_row.get("point_size") or 0)
        if point_size > 0:
            payload.spread = max_spread_points * point_size
            spread_resolution = "bot_max_spread_points_x_latest_point_size"

    control_name = bot.get("control_file") or CONTROL_FILE_NAME
    control_target = control_path(control_name, bot_files_root(bot))
    control_sha256 = ""
    control_version = 0
    control_file_exists = control_target.is_file()
    if control_file_exists:
        try:
            content = control_target.read_text(encoding="ascii", errors="ignore")
            control_sha256 = hashlib.sha256(content.encode("utf-8")).hexdigest()
            match = re.search(r"(?m)^control_version,(\d+)", content)
            control_version = int(match.group(1)) if match else 0
        except OSError:
            control_file_exists = False

    return {
        "bot_id": int(bot["id"]),
        "bot_name": bot.get("name") or "",
        "bot_status": bot.get("status") or "",
        "account_id": bot.get("account_id"),
        "symbol": requested_symbol,
        "timeframe": payload.timeframe.upper(),
        "strategy_mode": (bot.get("strategy_mode") or "adaptive").lower(),
        "autonomy_level": normalize_autonomy_level(bot.get("autonomy_level")),
        "atr_stop_mult": stop_mult,
        "atr_target_mult": target_mult,
        "max_bars": int(payload.max_bars),
        "bot_max_position_hold_hours": hold_hours,
        "bot_max_spread_points": max_spread_points,
        "fallback_spread_price": float(payload.spread),
        "fallback_spread_resolution": spread_resolution,
        "control_file": control_name,
        "control_file_exists": control_file_exists,
        "control_version": control_version,
        "control_sha256": control_sha256,
        "resolved_at": now_iso(),
    }


def run_scalp_train_job(job_id: str, payload: ScalpTrainRequest) -> None:
    update_job(job_id, status="running")
    execute("UPDATE training_runs SET status=? WHERE job_id=?", ("running", job_id))
    try:
        execution_contract = resolve_scalp_bot_execution_contract(payload) if payload.use_bot_execution_config else {}
        frame, feature_columns = build_feature_frame(
            symbol=normalize_symbol_for_storage(payload.symbol),
            timeframe=payload.timeframe.upper(),
            source=payload.source,
            include_macro=payload.include_macro,
            include_calendar=payload.include_calendar,
        )
        holdout_bars = int(payload.holdout_bars or 0)
        validation_frame = frame.iloc[:-holdout_bars].copy() if holdout_bars else frame
        if validation_frame["atr_14"].dropna().shape[0] < 100:
            raise RuntimeError("insufficient ATR history to scale scalp barriers")
        barriers = DynamicBarrierSpec(
            stop_atr_mult=payload.stop_atr_mult,
            target_atr_mult=payload.target_atr_mult,
            max_bars=payload.max_bars,
            expected_bar_minutes=timeframe_minutes(payload.timeframe),
        )
        cost = ScalpCostModel(
            spread=payload.spread,
            slippage_price=payload.slippage_price,
            commission_per_lot=payload.commission_per_lot,
            contract_size=payload.contract_size,
            quote_to_account_rate=payload.quote_to_account_rate,
        )
        minimum_rows = payload.min_train + payload.max_bars + payload.test_size
        if len(validation_frame) < minimum_rows:
            raise RuntimeError(
                f"insufficient rows after reserving holdout: {len(validation_frame)} usable, need at least {minimum_rows}"
            )
        result = train_scalp_model_v2(
            validation_frame, feature_columns,
            barriers=barriers, cost=cost,
            risk_per_trade_currency=payload.risk_per_trade_currency,
            n_splits=payload.n_splits,
            min_train=payload.min_train,
            test_size=payload.test_size,
            stress_spread=payload.spread_stress or None,
        )
        result["bot_execution_contract"] = execution_contract
        if holdout_bars:
            frozen_models = fit_final_scalp_models_v2(validation_frame, feature_columns, barriers=barriers, cost=cost)
            result["holdout"] = evaluate_scalp_models_v2(
                frozen_models,
                frame,
                feature_columns,
                barriers=barriers,
                cost=cost,
                thresholds=consensus_scalp_thresholds(result),
                start_index=len(validation_frame),
                risk_per_trade_currency=payload.risk_per_trade_currency,
                stress_spread=payload.spread_stress or None,
            )
        model_path = ""
        artifact_error = ""
        try:
            artifact_frame = validation_frame if holdout_bars else frame
            model_path, artifact_summary = write_scalp_shadow_artifact(
                payload=payload, result=result, frame=artifact_frame, feature_columns=feature_columns,
                barriers=barriers, cost=cost, execution_contract=execution_contract,
            )
            result["shadow_artifact"] = artifact_summary
        except Exception as exc:
            artifact_error = str(exc)[:500]
            result["shadow_artifact"] = {"execution_mode": "shadow_only", "error": artifact_error}
        governance = {}
        try:
            validation_start = validation_frame["timestamp"].iloc[0].isoformat() if len(validation_frame) else ""
            validation_end = validation_frame["timestamp"].iloc[-1].isoformat() if len(validation_frame) else ""
            holdout_frame = frame.iloc[len(validation_frame):] if holdout_bars else frame.iloc[0:0]
            holdout_start = holdout_frame["timestamp"].iloc[0].isoformat() if len(holdout_frame) else ""
            holdout_end = holdout_frame["timestamp"].iloc[-1].isoformat() if len(holdout_frame) else ""
            dataset_manifest = build_dataset_manifest(
                kind="scalp-triple-barrier",
                frame=frame,
                feature_columns=feature_columns,
                symbol=payload.symbol,
                timeframe=payload.timeframe,
                source=payload.source,
                horizon_bars=payload.max_bars,
                label_definition="v2 triple-barrier outcome: whether a fixed-direction next-open position with decision-bar dynamic ATR stop/target is net-profitable after spread, slippage, and commission before stop/target/time expiry",
                label_version=barriers.label_version,
                validation_method=f"expanding purged walk-forward, purge={payload.max_bars} bars, embargo=0, terminal_holdout={holdout_bars} bars",
                purge_bars=payload.max_bars,
                embargo_bars=0,
                cost_model={
                    "fallback_spread": cost.spread,
                    "spread_stress": payload.spread_stress or None,
                    "slippage_price_per_side": cost.slippage_price,
                    "commission_per_lot": cost.commission_per_lot,
                    "contract_size": cost.contract_size,
                    "quote_to_account_rate": cost.quote_to_account_rate,
                    "round_trip_cost_price_at_fallback_spread": cost.round_trip_cost_price(),
                    "spread_provenance_counts": (result.get("cost_model") or {}).get("spread_provenance_counts") or {},
                },
                extra={
                    "stop_atr_mult": payload.stop_atr_mult,
                    "target_atr_mult": payload.target_atr_mult,
                    "entry_timing": barriers.entry_timing,
                    "barrier_type": "dynamic_atr_decision_bar",
                    "bot_execution_contract": execution_contract,
                    "holdout_bars": holdout_bars,
                    "validation_rows_before_holdout": len(validation_frame),
                    "validation_window": {
                        "start_index": 0,
                        "end_index_exclusive": len(validation_frame),
                        "start_timestamp": validation_start,
                        "end_timestamp": validation_end,
                    },
                    "holdout_window": {
                        "start_index": len(validation_frame) if holdout_bars else None,
                        "end_index_exclusive": len(frame) if holdout_bars else None,
                        "start_timestamp": holdout_start,
                        "end_timestamp": holdout_end,
                    },
                    "calibration_method": CALIBRATION_METHOD_V2,
                    "model": scalp_model_spec(),
                    "source_lineage": source_lineage(),
                    "target_boundary": "entry-quality fixed-barrier diagnostic; does not fully simulate break-even, trailing, or session flattening",
                },
            )
            dataset_fingerprint = register_training_dataset(dataset_manifest)
            registry_id = register_model_artifact(
                job_id=job_id,
                artifact_type="scalp_shadow",
                model_path=model_path,
                symbol=payload.symbol,
                timeframe=payload.timeframe,
                source=payload.source,
                validation_edge=bool((result.get("shadow_artifact") or {}).get("validation_edge")),
                validation_summary={
                    "validation_edge": bool((result.get("shadow_artifact") or {}).get("validation_edge")),
                    "expectancy_r": (result.get("out_of_sample") or {}).get("expectancy_r"),
                    "trades": (result.get("out_of_sample") or {}).get("trades"),
                    "profit_factor": (result.get("out_of_sample") or {}).get("profit_factor"),
                    "max_drawdown_r": (result.get("out_of_sample") or {}).get("max_drawdown_r"),
                    "cost_share_of_gross_profit": (result.get("out_of_sample") or {}).get("cost_share_of_gross_profit"),
                    "out_of_sample": result.get("out_of_sample") or {},
                    "holdout": result.get("holdout") or {},
                    "fragile_edge": bool(result.get("fragile_edge")),
                },
                dataset_fingerprint_value=dataset_fingerprint,
                artifact_sha256_value=(result.get("shadow_artifact") or {}).get("artifact_sha256") or "",
                manifest={"dataset_manifest": dataset_manifest, "deployment_boundary": "shadow-only artifact"},
            ) if model_path else None
            governance = {
                "dataset_fingerprint": dataset_fingerprint,
                "model_registry_id": registry_id,
                "status": "shadow_candidate" if registry_id else "artifact_unavailable",
            }
        except Exception as exc:
            governance = {"error": f"dataset/model governance registration failed: {str(exc)[:300]}"}
        result["governance"] = governance
        metrics_json = json.dumps(jsonable(result))
        config = {"kind": "scalp-train", **payload.model_dump(mode="json")}
        execute(
            """
            UPDATE training_runs
            SET status=?,rows_total=?,rows_train=?,rows_test=?,data_start=?,data_end=?,metrics=?,config=?,model_path=?,error='',completed_at=CURRENT_TIMESTAMP
            WHERE job_id=?
            """,
            (
                "completed", len(frame), result["folds"][-1]["train_rows"] if result["folds"] else 0,
                result["out_of_sample"]["oos_sample_size"],
                str(frame["timestamp"].iloc[0]), str(frame["timestamp"].iloc[-1]),
                metrics_json, json.dumps(config), model_path, job_id,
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
    if payload.source not in ALLOWED_TRAINING_SOURCES:
        raise HTTPException(status_code=400, detail="unsupported training data source")
    job = create_job("scalp-train", payload.model_dump(mode="json"))
    execute(
        """
        INSERT INTO training_runs(job_id,status,symbol,timeframe,source,horizon_bars,config)
        VALUES(?,?,?,?,?,?,?)
        """,
        (
            job["id"], "queued", normalize_symbol_for_storage(payload.symbol), payload.timeframe.upper(), payload.source,
            payload.max_bars, json.dumps({"kind": "scalp-train", **payload.model_dump(mode="json")}),
        ),
    )
    thread = threading.Thread(target=run_scalp_train_job, args=(job["id"], payload), daemon=True)
    thread.start()
    return public_job(job)


@router.post("/scalp-shadow")
def scalp_shadow_refresh(payload: PredictRequest) -> dict:
    try:
        return refresh_scalp_shadow(
            model_path=payload.model_path,
            symbol=payload.symbol,
            timeframe=payload.timeframe,
            source=payload.source,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/scalp-shadow/evaluate")
def scalp_shadow_evaluate() -> dict:
    return evaluate_pending_scalp_shadow()


@router.get("/scalp-shadow")
def scalp_shadow_latest(limit: int = 10) -> dict:
    return latest_shadow_predictions(limit=limit)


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
            job["id"], "queued", normalize_symbol_for_storage(payload.symbol), payload.timeframe.upper(), payload.source,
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


def public_dataset_row(item: dict) -> dict:
    result = dict(item)
    for field in ("cost_model", "manifest"):
        try:
            result[field] = json.loads(result.get(field) or "{}")
        except ValueError:
            result[field] = {}
    return result


@router.get("/datasets")
def list_training_datasets(limit: int = 30) -> dict:
    limit = max(1, min(100, limit))
    items = [
        public_dataset_row(item)
        for item in rows("SELECT * FROM training_datasets ORDER BY id DESC LIMIT ?", (limit,))
    ]
    return {
        "items": items,
        "boundary": "Dataset manifests describe reproducibility and label/cost assumptions; they do not prove future profitability.",
    }


@router.get("/registry")
def training_model_registry(limit: int = 50) -> dict:
    return {
        "items": list_model_registry(limit=limit),
        "summary": registry_summary(),
        "read_boundary": "Read-only registry inspection does not backfill or mutate governance state; use POST /registry/backfill explicitly for legacy artifact registration.",
    }


@router.post("/registry/backfill")
def backfill_training_registry() -> dict:
    return backfill_model_registry()


@router.post("/registry/{model_id}/review")
def review_training_model(model_id: int, payload: ModelReviewRequest) -> dict:
    try:
        return review_model_artifact(model_id, action=payload.action, reason=payload.reason)
    except ValueError as exc:
        raise HTTPException(status_code=400 if "not found" not in str(exc) else 404, detail=str(exc)) from exc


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
