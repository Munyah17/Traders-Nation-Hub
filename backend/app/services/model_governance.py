"""Versioned dataset manifests and shadow-model governance.

The registry deliberately governs research/shadow evidence only. Promoting a row to
``shadow_champion`` does not activate live trading, change position sizing, or weaken
any deterministic control. It simply marks the evidence artifact that future shadow
comparisons should treat as the current reference.
"""

import hashlib
import json
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..db import connect, execute, row, rows

SHADOW_STATUSES = {"shadow_candidate", "shadow_champion", "rejected", "retired"}


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def feature_columns_hash(feature_columns: list[str]) -> str:
    return sha256_text(canonical_json(list(feature_columns or [])))


def frame_data_hash(frame, feature_columns: list[str] | None = None) -> str:
    hasher = hashlib.sha256()
    if "timestamp" in frame:
        hasher.update(frame["timestamp"].astype("int64").to_numpy().tobytes())
    price_columns = [column for column in ("open", "high", "low", "close", "volume", "tick_volume") if column in frame]
    feature_columns = [
        column
        for column in (feature_columns or [])
        if column in frame and column not in price_columns and column != "timestamp"
    ]
    value_columns = price_columns + feature_columns
    if value_columns:
        hasher.update(canonical_json(value_columns).encode("utf-8"))
        try:
            hasher.update(frame[value_columns].to_numpy(dtype=float, copy=True).tobytes())
        except (TypeError, ValueError):
            hasher.update(frame[value_columns].to_csv(index=False).encode("utf-8"))
    return hasher.hexdigest()


def dataset_fingerprint(manifest: dict) -> str:
    identity = {
        "kind": manifest.get("kind"),
        "symbol": manifest.get("symbol"),
        "timeframe": manifest.get("timeframe"),
        "source": manifest.get("source"),
        "horizon_bars": manifest.get("horizon_bars"),
        "feature_hash": manifest.get("feature_hash"),
        "label_definition": manifest.get("label_definition"),
        "label_version": manifest.get("label_version"),
        "cost_model": manifest.get("cost_model") or {},
        "validation_method": manifest.get("validation_method"),
        "purge_bars": manifest.get("purge_bars"),
        "embargo_bars": manifest.get("embargo_bars"),
        "data_sha256": manifest.get("data_sha256"),
    }
    return sha256_text(canonical_json(identity))


def build_dataset_manifest(
    *,
    kind: str,
    frame,
    feature_columns: list[str],
    symbol: str,
    timeframe: str,
    source: str,
    horizon_bars: int,
    label_definition: str,
    label_version: str,
    validation_method: str,
    purge_bars: int = 0,
    embargo_bars: int = 0,
    cost_model: dict | None = None,
    extra: dict | None = None,
) -> dict:
    timestamps = frame["timestamp"] if "timestamp" in frame else []
    manifest = {
        "kind": kind,
        "symbol": symbol.upper(),
        "timeframe": timeframe.upper(),
        "source": source,
        "horizon_bars": int(horizon_bars or 0),
        "rows_total": int(len(frame)),
        "feature_count": int(len(feature_columns or [])),
        "feature_columns": list(feature_columns or []),
        "feature_hash": feature_columns_hash(feature_columns),
        "label_definition": label_definition,
        "label_version": label_version,
        "cost_model": cost_model or {},
        "validation_method": validation_method,
        "purge_bars": int(purge_bars or 0),
        "embargo_bars": int(embargo_bars or 0),
        "data_start": timestamps.iloc[0].isoformat() if len(frame) else "",
        "data_end": timestamps.iloc[-1].isoformat() if len(frame) else "",
        "data_sha256": frame_data_hash(frame, feature_columns) if len(frame) else "",
        "created_at": utc_now_iso(),
        "extra": extra or {},
    }
    manifest["fingerprint"] = dataset_fingerprint(manifest)
    return manifest


def register_training_dataset(manifest: dict) -> str:
    fingerprint = manifest.get("fingerprint") or dataset_fingerprint(manifest)
    execute(
        """
        INSERT OR IGNORE INTO training_datasets(
            fingerprint,kind,symbol,timeframe,source,horizon_bars,rows_total,feature_count,feature_hash,
            label_definition,label_version,cost_model,validation_method,purge_bars,embargo_bars,
            data_start,data_end,data_sha256,manifest
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            fingerprint,
            manifest.get("kind") or "",
            manifest.get("symbol") or "",
            manifest.get("timeframe") or "",
            manifest.get("source") or "",
            int(manifest.get("horizon_bars") or 0),
            int(manifest.get("rows_total") or 0),
            int(manifest.get("feature_count") or 0),
            manifest.get("feature_hash") or "",
            manifest.get("label_definition") or "",
            manifest.get("label_version") or "",
            canonical_json(manifest.get("cost_model") or {}),
            manifest.get("validation_method") or "",
            int(manifest.get("purge_bars") or 0),
            int(manifest.get("embargo_bars") or 0),
            manifest.get("data_start") or "",
            manifest.get("data_end") or "",
            manifest.get("data_sha256") or "",
            canonical_json(manifest),
        ),
    )
    return fingerprint


def decode_json(value: str, fallback):
    try:
        decoded = json.loads(value or "")
    except ValueError:
        return fallback
    return decoded if isinstance(decoded, type(fallback)) else fallback


def merge_missing_json(existing: dict, incoming: dict) -> dict:
    merged = dict(existing or {})
    for key, value in (incoming or {}).items():
        if key not in merged or merged[key] in (None, "", {}, []):
            merged[key] = value
    return merged


def register_model_artifact(
    *,
    training_run_id: int | None = None,
    job_id: str = "",
    artifact_type: str,
    model_path: str,
    symbol: str,
    timeframe: str,
    source: str,
    validation_edge: bool = False,
    validation_summary: dict | None = None,
    dataset_fingerprint_value: str = "",
    manifest: dict | None = None,
) -> int | None:
    if not model_path:
        return None
    if training_run_id is None and job_id:
        found = row("SELECT id FROM training_runs WHERE job_id=?", (job_id,))
        training_run_id = int(found["id"]) if found else None
    execute(
        """
        INSERT OR IGNORE INTO model_registry(
            training_run_id,job_id,artifact_type,model_path,symbol,timeframe,source,role,status,
            validation_edge,validation_summary,dataset_fingerprint,manifest
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            training_run_id,
            job_id,
            artifact_type,
            model_path,
            symbol.upper(),
            timeframe.upper(),
            source,
            "challenger",
            "shadow_candidate",
            int(bool(validation_edge)),
            canonical_json(validation_summary or {}),
            dataset_fingerprint_value,
            canonical_json(manifest or {}),
        ),
    )
    found = row("SELECT * FROM model_registry WHERE model_path=?", (model_path,))
    if not found:
        return None

    updates: dict[str, Any] = {}
    if found.get("training_run_id") is None and training_run_id is not None:
        updates["training_run_id"] = training_run_id
    if not found.get("job_id") and job_id:
        updates["job_id"] = job_id
    existing_summary = decode_json(found.get("validation_summary"), {})
    merged_summary = merge_missing_json(existing_summary, validation_summary or {})
    if merged_summary != existing_summary:
        updates["validation_summary"] = canonical_json(merged_summary)
    if validation_edge and not found.get("validation_edge"):
        updates["validation_edge"] = 1
    if dataset_fingerprint_value and not found.get("dataset_fingerprint"):
        updates["dataset_fingerprint"] = dataset_fingerprint_value
    existing_manifest = decode_json(found.get("manifest"), {})
    merged_manifest = merge_missing_json(existing_manifest, manifest or {})
    if merged_manifest != existing_manifest:
        updates["manifest"] = canonical_json(merged_manifest)
    if updates:
        assignments = ",".join(f"{column}=?" for column in updates)
        execute(
            f"UPDATE model_registry SET {assignments},updated_at=CURRENT_TIMESTAMP WHERE id=?",
            (*updates.values(), int(found["id"])),
        )
    return int(found["id"])


def public_registry_row(item: dict) -> dict:
    result = dict(item)
    result["validation_edge"] = bool(result.get("validation_edge"))
    result["validation_summary"] = decode_json(result.get("validation_summary"), {})
    result["manifest"] = decode_json(result.get("manifest"), {})
    result["governance_boundary"] = "shadow/research governance only; this status does not activate live trading or alter risk controls"
    return result


def list_model_registry(limit: int = 50) -> list[dict]:
    limit = max(1, min(200, int(limit)))
    return [public_registry_row(item) for item in rows("SELECT * FROM model_registry ORDER BY id DESC LIMIT ?", (limit,))]


def registry_state_for_model_path(model_path: str) -> dict:
    found = row("SELECT status,role,validation_edge FROM model_registry WHERE model_path=?", (model_path,))
    return found or {"status": "unregistered", "role": "challenger", "validation_edge": 0}


def shadow_champion_model_path(artifact_type: str, symbol: str | None = None, timeframe: str | None = None, source: str | None = None) -> str:
    clauses = ["artifact_type=?", "role='champion'", "status='shadow_champion'"]
    params: list[str] = [artifact_type]
    if symbol:
        clauses.append("symbol=?")
        params.append(symbol.upper())
    if timeframe:
        clauses.append("timeframe=?")
        params.append(timeframe.upper())
    if source:
        clauses.append("source=?")
        params.append(source)
    found = row(
        f"SELECT model_path FROM model_registry WHERE {' AND '.join(clauses)} ORDER BY updated_at DESC LIMIT 1",
        tuple(params),
    )
    return (found or {}).get("model_path") or ""


def registry_summary() -> dict:
    counts = rows("SELECT status, COUNT(*) AS count FROM model_registry GROUP BY status")
    champions = rows(
        """
        SELECT artifact_type,symbol,timeframe,source,model_path,validation_edge,updated_at
        FROM model_registry
        WHERE role='champion' AND status='shadow_champion'
        ORDER BY updated_at DESC
        """
    )
    artifact_count = row("SELECT COUNT(*) AS count FROM model_registry") or {"count": 0}
    dataset_count = row("SELECT COUNT(*) AS count FROM training_datasets") or {"count": 0}
    latest_dataset = row("SELECT MAX(created_at) AS latest FROM training_datasets") or {"latest": None}
    return {
        "artifacts": int(artifact_count.get("count") or 0),
        "datasets": int(dataset_count.get("count") or 0),
        "latest_dataset_at": latest_dataset.get("latest") or "",
        "status_counts": {item["status"]: item["count"] for item in counts},
        "shadow_champion_count": len(champions),
        "shadow_champions": champions,
        "boundary": "Continuous collection and shadow evaluation may run continuously; production promotion remains manual and is not implemented by this registry.",
    }


def review_model_artifact(model_id: int, *, action: str, reason: str = "") -> dict:
    found = row("SELECT * FROM model_registry WHERE id=?", (int(model_id),))
    if not found:
        raise ValueError("model registry row not found")
    action = (action or "").strip()
    if action not in {"promote-shadow-champion", "reject", "reset-to-challenger", "retire"}:
        raise ValueError("action must be promote-shadow-champion, reject, reset-to-challenger, or retire")
    reason = (reason or "")[:500]
    if action == "promote-shadow-champion":
        if not found.get("validation_edge"):
            raise ValueError("cannot promote a shadow champion without positive validation-edge evidence")
        if not Path(found.get("model_path") or "").is_file():
            raise ValueError("cannot promote a shadow champion when the artifact file is missing")
    with closing(connect()) as conn:
        with conn:
            if action == "promote-shadow-champion":
                conn.execute(
                    """
                    UPDATE model_registry
                    SET role='challenger',status='shadow_candidate',updated_at=CURRENT_TIMESTAMP
                    WHERE artifact_type=? AND symbol=? AND timeframe=? AND source=? AND role='champion'
                    """,
                    (found["artifact_type"], found["symbol"], found["timeframe"], found["source"]),
                )
                conn.execute(
                    """
                    UPDATE model_registry
                    SET role='champion',status='shadow_champion',review_reason=?,reviewed_at=CURRENT_TIMESTAMP,updated_at=CURRENT_TIMESTAMP
                    WHERE id=?
                    """,
                    (reason, model_id),
                )
            elif action == "reject":
                conn.execute(
                    """
                    UPDATE model_registry
                    SET role='challenger',status='rejected',review_reason=?,reviewed_at=CURRENT_TIMESTAMP,updated_at=CURRENT_TIMESTAMP
                    WHERE id=?
                    """,
                    (reason, model_id),
                )
            elif action == "retire":
                conn.execute(
                    """
                    UPDATE model_registry
                    SET role='challenger',status='retired',review_reason=?,reviewed_at=CURRENT_TIMESTAMP,updated_at=CURRENT_TIMESTAMP
                    WHERE id=?
                    """,
                    (reason, model_id),
                )
            else:
                conn.execute(
                    """
                    UPDATE model_registry
                    SET role='challenger',status='shadow_candidate',review_reason=?,reviewed_at=CURRENT_TIMESTAMP,updated_at=CURRENT_TIMESTAMP
                    WHERE id=?
                    """,
                    (reason, model_id),
                )
    updated = row("SELECT * FROM model_registry WHERE id=?", (int(model_id),))
    return public_registry_row(updated)


def infer_artifact_type(config: dict, metrics: dict) -> str:
    if (config or {}).get("kind") == "scalp-train" or (metrics or {}).get("shadow_artifact"):
        return "scalp_shadow"
    return "directional_research"


def validation_summary_from_run(config: dict, metrics: dict) -> dict:
    if (config or {}).get("kind") == "scalp-train":
        artifact = (metrics or {}).get("shadow_artifact") or {}
        return {
            "validation_edge": bool(artifact.get("validation_edge")),
            "out_of_sample": (metrics or {}).get("out_of_sample") or {},
            "holdout": (metrics or {}).get("holdout") or {},
            "fragile_edge": bool((metrics or {}).get("fragile_edge")),
        }
    return {
        "validation_edge": False,
        "walk_forward_aggregate": ((metrics or {}).get("walk_forward") or {}).get("aggregate") or {},
        "warning": (metrics or {}).get("interpretation_warning") or "",
    }


def backfill_model_registry() -> dict:
    """Register previously completed artifacts without changing their review state."""
    created_or_updated = 0
    candidates = rows(
        """
        SELECT * FROM training_runs
        WHERE status='completed' AND model_path!=''
        ORDER BY id DESC
        LIMIT 200
        """
    )
    for item in candidates:
        config = decode_json(item.get("config"), {})
        metrics = decode_json(item.get("metrics"), {})
        artifact_type = infer_artifact_type(config, metrics)
        validation_summary = validation_summary_from_run(config, metrics)
        validation_edge = bool(validation_summary.get("validation_edge"))
        result = register_model_artifact(
            training_run_id=int(item["id"]),
            job_id=item.get("job_id") or "",
            artifact_type=artifact_type,
            model_path=item.get("model_path") or "",
            symbol=item.get("symbol") or "",
            timeframe=item.get("timeframe") or "",
            source=item.get("source") or "",
            validation_edge=validation_edge,
            validation_summary=validation_summary,
            manifest={"backfilled": True, "training_run_id": item.get("id")},
        )
        created_or_updated += int(result is not None)
    return {"artifacts_registered_or_updated": created_or_updated, "scanned": len(candidates)}
