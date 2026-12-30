"""Versioned dataset manifests and shadow-model governance.

The registry deliberately governs research/shadow evidence only. Promoting a row to
``shadow_champion`` does not activate live trading, change position sizing, or weaken
any deterministic control. It simply marks the evidence artifact that future shadow
comparisons should treat as the current reference.
"""

import hashlib
import json
import subprocess
import sys
from contextlib import closing
from datetime import datetime, timezone
from importlib import metadata as package_metadata
from pathlib import Path
from typing import Any

from ..config import PROJECT_ROOT
from ..db import connect, execute, row, rows
from .market_data import normalize_symbol_for_storage

SHADOW_STATUSES = {"shadow_candidate", "shadow_champion", "rejected", "retired"}
CORRECTED_SCALP_LABEL_VERSIONS = {
    "scalp-triple-barrier-dynamic-atr-next-open-v2",
    "scalp-ea-management-next-open-ohlc-v3",
}
MIN_SHADOW_CHAMPION_FORWARD_EPISODES = 5


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def sha256_file(path: str | Path) -> str:
    file_path = Path(path)
    if not file_path.is_file():
        return ""
    hasher = hashlib.sha256()
    with file_path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def git_output(arguments: list[str]) -> str:
    try:
        completed = subprocess.run(
            ["git", *arguments],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            timeout=8,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return (completed.stdout or "").strip() if completed.returncode == 0 else ""


def source_lineage() -> dict:
    """Minimum sufficient software lineage for a locally produced training artifact.

    The dirty-tree fingerprint intentionally stores hashes rather than proprietary or
    potentially sensitive uncommitted source text. Training remains allowed when the
    tree is dirty, but the artifact is explicitly marked non-clean.
    """
    commit = git_output(["rev-parse", "HEAD"])
    status = git_output(["status", "--porcelain"])
    diff = git_output(["diff", "--binary"])
    staged_diff = git_output(["diff", "--cached", "--binary"])
    untracked = [item for item in git_output(["ls-files", "--others", "--exclude-standard"]).splitlines() if item]
    untracked_hashes = {}
    for relative in untracked:
        candidate = PROJECT_ROOT / relative
        if candidate.is_file() and candidate.stat().st_size <= 20 * 1024 * 1024:
            untracked_hashes[relative] = sha256_file(candidate)
    untracked_fingerprint = sha256_text(canonical_json(untracked_hashes)) if untracked_hashes else ""
    packages = {}
    for package in ("numpy", "pandas", "scikit-learn", "joblib", "TA-Lib"):
        try:
            packages[package] = package_metadata.version(package)
        except package_metadata.PackageNotFoundError:
            packages[package] = ""
    return {
        "lineage_version": "minimum-sufficient-v1",
        "git_commit": commit,
        "working_tree_clean": not bool(status),
        "working_tree_status_sha256": sha256_text(status) if status else "",
        "uncommitted_diff_sha256": sha256_text(staged_diff + "\n" + diff + "\n" + untracked_fingerprint) if status else "",
        "untracked_file_sha256": untracked_hashes,
        "python_version": sys.version.split()[0],
        "package_versions": packages,
        "captured_at": utc_now_iso(),
    }


def feature_columns_hash(feature_columns: list[str]) -> str:
    return sha256_text(canonical_json(list(feature_columns or [])))


def frame_data_hash(frame, feature_columns: list[str] | None = None) -> str:
    hasher = hashlib.sha256()
    if "timestamp" in frame:
        hasher.update(frame["timestamp"].astype("int64").to_numpy().tobytes())
    price_columns = [
        column
        for column in ("open", "high", "low", "close", "volume", "tick_volume", "spread_points", "spread_price", "point_size")
        if column in frame
    ]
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
    context_columns = [
        column
        for column in ("broker_server", "broker_company", "account_login", "server_timezone_model", "spread_provenance")
        if column in frame
    ]
    if context_columns:
        hasher.update(canonical_json(context_columns).encode("utf-8"))
        hasher.update(frame[context_columns].fillna("").astype(str).to_csv(index=False).encode("utf-8"))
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
    context_columns = [
        column
        for column in ("broker_server", "broker_company", "account_login", "server_timezone_model", "import_batch", "spread_provenance")
        if column in frame
    ]
    market_contexts = []
    if context_columns and len(frame):
        context_frame = frame[context_columns].fillna("").astype(str)
        for values, count in context_frame.value_counts().head(20).items():
            if not isinstance(values, tuple):
                values = (values,)
            market_contexts.append({**dict(zip(context_columns, values)), "rows": int(count)})
    manifest = {
        "kind": kind,
        "symbol": normalize_symbol_for_storage(symbol),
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
        "market_contexts": market_contexts,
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
    artifact_sha256_value: str = "",
    manifest: dict | None = None,
) -> int | None:
    if not model_path:
        return None
    if training_run_id is None and job_id:
        found = row("SELECT id FROM training_runs WHERE job_id=?", (job_id,))
        training_run_id = int(found["id"]) if found else None
    artifact_hash = artifact_sha256_value or sha256_file(model_path)
    artifact_manifest = dict(manifest or {})
    if artifact_hash:
        artifact_manifest.setdefault("artifact_sha256", artifact_hash)
    artifact_manifest.setdefault("source_lineage", source_lineage())
    execute(
        """
        INSERT OR IGNORE INTO model_registry(
            training_run_id,job_id,artifact_type,model_path,symbol,timeframe,source,role,status,
            validation_edge,validation_summary,dataset_fingerprint,artifact_sha256,manifest
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            training_run_id,
            job_id,
            artifact_type,
            model_path,
            normalize_symbol_for_storage(symbol),
            timeframe.upper(),
            source,
            "challenger",
            "shadow_candidate",
            int(bool(validation_edge)),
            canonical_json(validation_summary or {}),
            dataset_fingerprint_value,
            artifact_hash,
            canonical_json(artifact_manifest),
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
    if artifact_hash and not found.get("artifact_sha256"):
        updates["artifact_sha256"] = artifact_hash
    existing_manifest = decode_json(found.get("manifest"), {})
    merged_manifest = merge_missing_json(existing_manifest, artifact_manifest)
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
        params.append(normalize_symbol_for_storage(symbol))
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


def registry_lineage_gate_report(found: dict) -> dict:
    """Minimum lineage/artifact-integrity gates for scalp shadow-champion promotion."""
    manifest = decode_json(found.get("manifest"), {})
    dataset_manifest = decode_json(manifest.get("dataset_manifest"), {}) if isinstance(manifest.get("dataset_manifest"), str) else (manifest.get("dataset_manifest") or {})
    if not isinstance(dataset_manifest, dict):
        dataset_manifest = {}
    dataset_fingerprint = found.get("dataset_fingerprint") or dataset_manifest.get("fingerprint") or ""
    dataset_row = row("SELECT fingerprint,data_sha256,manifest FROM training_datasets WHERE fingerprint=?", (dataset_fingerprint,)) if dataset_fingerprint else None
    stored_dataset_manifest = decode_json((dataset_row or {}).get("manifest"), {}) if dataset_row else {}
    label_version = (
        dataset_manifest.get("label_version")
        or stored_dataset_manifest.get("label_version")
        or manifest.get("label_version")
        or ""
    )
    source_lineage_value = (
        manifest.get("source_lineage")
        or (dataset_manifest.get("extra") or {}).get("source_lineage")
        or (stored_dataset_manifest.get("extra") or {}).get("source_lineage")
        or {}
    )
    artifact_path = found.get("model_path") or ""
    artifact_exists = bool(artifact_path and Path(artifact_path).is_file())
    recorded_hash = found.get("artifact_sha256") or manifest.get("artifact_sha256") or ""
    actual_hash = sha256_file(artifact_path) if artifact_exists else ""
    checks = {
        "artifact_file_exists": artifact_exists,
        "artifact_sha256_recorded": bool(recorded_hash),
        "artifact_sha256_matches_file": bool(recorded_hash and actual_hash and recorded_hash == actual_hash),
        "dataset_fingerprint_recorded": bool(dataset_fingerprint),
        "dataset_registered": bool(dataset_row),
        "dataset_hash_recorded": bool((dataset_row or {}).get("data_sha256") or dataset_manifest.get("data_sha256")),
        "corrected_label_version": label_version in CORRECTED_SCALP_LABEL_VERSIONS,
        "source_lineage_present": bool(source_lineage_value.get("git_commit") or source_lineage_value.get("captured_at")),
        "validation_edge_positive": bool(found.get("validation_edge")),
    }
    missing = [key for key, passed in checks.items() if not passed]
    return {
        "passed": not missing,
        "checks": checks,
        "missing": missing,
        "label_version": label_version,
        "dataset_fingerprint": dataset_fingerprint,
    }


def shadow_forward_episode_count(model_path: str, since: str = "") -> int:
    clauses = [
        "o.model_path=?",
        "o.outcome_role='selected'",
        "o.hit!=''",
        "o.net_r IS NOT NULL",
    ]
    params: list[str] = [model_path]
    if since:
        clauses.append("datetime(p.created_at)>=datetime(?)")
        params.append(since)
    found = row(
        f"""
        SELECT COUNT(DISTINCT p.id) AS count
        FROM scalp_shadow_outcomes o
        JOIN scalp_shadow_predictions p ON p.id=o.prediction_id
        WHERE {' AND '.join(clauses)}
        """,
        tuple(params),
    )
    return int((found or {}).get("count") or 0)


def review_model_artifact(model_id: int, *, action: str, reason: str = "") -> dict:
    found = row("SELECT * FROM model_registry WHERE id=?", (int(model_id),))
    if not found:
        raise ValueError("model registry row not found")
    action = (action or "").strip()
    if action not in {"promote-shadow-champion", "reject", "reset-to-challenger", "retire", "rollback-shadow-champion"}:
        raise ValueError("action must be promote-shadow-champion, reject, reset-to-challenger, retire, or rollback-shadow-champion")
    reason = (reason or "")[:500]
    if action == "promote-shadow-champion":
        if not found.get("validation_edge"):
            raise ValueError("cannot promote a shadow champion without positive validation-edge evidence")
        lineage_gate = registry_lineage_gate_report(found)
        if not lineage_gate["passed"]:
            raise ValueError("cannot promote a shadow champion until lineage/artifact gates pass: " + ",".join(lineage_gate["missing"]))
        forward_episodes = 0
        if found.get("artifact_type") == "scalp_shadow":
            forward_episodes = shadow_forward_episode_count(found.get("model_path") or "", found.get("created_at") or "")
            if forward_episodes < MIN_SHADOW_CHAMPION_FORWARD_EPISODES:
                raise ValueError(
                    "cannot promote a scalp shadow champion with fewer than "
                    f"{MIN_SHADOW_CHAMPION_FORWARD_EPISODES} completed forward shadow episodes "
                    f"for this exact artifact (currently {forward_episodes})"
                )
    rollback_target = None
    if action == "rollback-shadow-champion":
        if found.get("role") != "champion" or found.get("status") != "shadow_champion":
            raise ValueError("only the current shadow champion can be rolled back")
        previous_id = found.get("replaced_champion_id")
        if not previous_id:
            raise ValueError("no previous shadow champion lineage is recorded")
        rollback_target = row("SELECT * FROM model_registry WHERE id=?", (int(previous_id),))
        if not rollback_target:
            raise ValueError("previous shadow champion registry row is missing")
        if not rollback_target.get("validation_edge"):
            raise ValueError("previous shadow champion no longer has positive validation-edge evidence")
        rollback_lineage_gate = registry_lineage_gate_report(rollback_target)
        if not rollback_lineage_gate["passed"]:
            raise ValueError("previous shadow champion lineage/artifact gates do not pass: " + ",".join(rollback_lineage_gate["missing"]))
    with closing(connect()) as conn:
        with conn:
            if action == "promote-shadow-champion":
                previous = conn.execute(
                    """
                    SELECT id FROM model_registry
                    WHERE artifact_type=? AND symbol=? AND timeframe=? AND source=? AND role='champion'
                    ORDER BY updated_at DESC LIMIT 1
                    """,
                    (found["artifact_type"], found["symbol"], found["timeframe"], found["source"]),
                ).fetchone()
                previous_id = int(previous["id"]) if previous else None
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
                    SET role='champion',status='shadow_champion',replaced_champion_id=?,review_reason=?,reviewed_at=CURRENT_TIMESTAMP,updated_at=CURRENT_TIMESTAMP
                    WHERE id=?
                    """,
                    (previous_id, reason, model_id),
                )
            elif action == "rollback-shadow-champion":
                target_id = int(rollback_target["id"])
                conn.execute(
                    """
                    UPDATE model_registry
                    SET role='challenger',status='shadow_candidate',review_reason=?,reviewed_at=CURRENT_TIMESTAMP,updated_at=CURRENT_TIMESTAMP
                    WHERE id=?
                    """,
                    (reason, model_id),
                )
                conn.execute(
                    """
                    UPDATE model_registry
                    SET role='champion',status='shadow_champion',replaced_champion_id=?,review_reason=?,reviewed_at=CURRENT_TIMESTAMP,updated_at=CURRENT_TIMESTAMP
                    WHERE id=?
                    """,
                    (model_id, reason, target_id),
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
    base_backfill_lineage = source_lineage()
    base_backfill_lineage["lineage_scope"] = "backfill-time environment only; original training-time lineage is unknown for this legacy artifact"
    for item in candidates:
        config = decode_json(item.get("config"), {})
        metrics = decode_json(item.get("metrics"), {})
        artifact_type = infer_artifact_type(config, metrics)
        validation_summary = validation_summary_from_run(config, metrics)
        validation_edge = bool(validation_summary.get("validation_edge"))
        backfill_lineage = dict(base_backfill_lineage)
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
            manifest={"backfilled": True, "training_run_id": item.get("id"), "source_lineage": backfill_lineage},
        )
        created_or_updated += int(result is not None)
    return {"artifacts_registered_or_updated": created_or_updated, "scanned": len(candidates)}
