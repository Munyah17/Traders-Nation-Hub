import re
import shutil
import subprocess
import sys
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from ..config import DEFAULT_MT5_MQL5_ROOT, PROJECT_ROOT
from ..services.tester_reports import report_detail, report_file, scan_reports

router = APIRouter(prefix="/api/backtests", tags=["backtests"])

JOBS: dict[str, dict] = {}
JOBS_LOCK = threading.Lock()
DATE_RE = re.compile(r"^\d{4}\.\d{2}\.\d{2}$")
INPUT_RE = re.compile(r"^Inp[A-Za-z0-9_]*$")


class CompileRequest(BaseModel):
    file: str | None = None
    install: bool = True


class BacktestRequest(BaseModel):
    symbol: str = "XAUUSD"
    period: str = "M15"
    date_from: str = Field(alias="from")
    date_to: str = Field(alias="to")
    model: int = 4
    deposit: float = 10000
    currency: str = "USD"
    leverage: str = "1:100"
    delay_ms: int = 0
    inputs: dict[str, str] = Field(default_factory=dict)


def public_job(job: dict) -> dict:
    return {key: value for key, value in job.items() if key != "command"}


def update_job(job_id: str, **changes) -> None:
    with JOBS_LOCK:
        JOBS[job_id].update(changes)


def run_backtest_job(job_id: str, command: list[str]) -> None:
    update_job(job_id, status="running")
    try:
        result = subprocess.run(
            command,
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            timeout=7200,
        )
        output = (result.stdout or "") + ("\nSTDERR:\n" + result.stderr if result.stderr else "")
        update_job(
            job_id,
            status="completed" if result.returncode == 0 else "failed",
            returncode=result.returncode,
            output=output[-30000:],
            finished_at=datetime.now(timezone.utc).isoformat(),
        )
    except subprocess.TimeoutExpired:
        update_job(job_id, status="failed", returncode=504, output="Strategy Tester timed out", finished_at=datetime.now(timezone.utc).isoformat())
    except OSError as exc:
        update_job(job_id, status="failed", returncode=500, output=str(exc), finished_at=datetime.now(timezone.utc).isoformat())


def validate_backtest(payload: BacktestRequest) -> None:
    if not DATE_RE.match(payload.date_from) or not DATE_RE.match(payload.date_to):
        raise HTTPException(status_code=400, detail="dates must use YYYY.MM.DD")
    if payload.model not in {0, 1, 2, 4}:
        raise HTTPException(status_code=400, detail="model must be 0, 1, 2, or 4")
    if not 0 <= payload.delay_ms <= 10000:
        raise HTTPException(status_code=400, detail="delay_ms must be between 0 and 10000")
    if payload.deposit <= 0 or payload.deposit > 100000000:
        raise HTTPException(status_code=400, detail="deposit is outside supported bounds")
    for key, value in payload.inputs.items():
        if not INPUT_RE.match(key):
            raise HTTPException(status_code=400, detail=f"unsupported EA input name: {key}")
        if "\n" in value or "\r" in value or len(value) > 120:
            raise HTTPException(status_code=400, detail=f"unsafe value for EA input {key}")


@router.post("/compile")
def compile_mql5(payload: CompileRequest) -> dict:
    script = PROJECT_ROOT / "tools" / "compile_mql5_local.py"
    if not script.is_file():
        raise HTTPException(status_code=500, detail="compile wrapper not found")
    command = [sys.executable, str(script)]
    if payload.file:
        command.append(payload.file)
    if not payload.install:
        command.append("--no-install")
    try:
        result = subprocess.run(command, cwd=PROJECT_ROOT, capture_output=True, text=True, timeout=360)
    except subprocess.TimeoutExpired as exc:
        raise HTTPException(status_code=504, detail="MetaEditor compile timed out") from exc
    return {
        "success": result.returncode == 0,
        "returncode": result.returncode,
        "stdout": result.stdout[-12000:],
        "stderr": result.stderr[-4000:],
    }


@router.post("/run", status_code=202)
def run_backtest(payload: BacktestRequest) -> dict:
    validate_backtest(payload)
    runner = PROJECT_ROOT / "tools" / "mq5skills" / "tools" / "run_mt5_tester.py"
    expert = PROJECT_ROOT / "mql5" / "Experts" / "MoneyMore" / "MoneyMoreAutonomousEA.mq5"
    if not runner.is_file() or not expert.is_file():
        raise HTTPException(status_code=500, detail="tester runner or expert source not found")

    project_include = PROJECT_ROOT / "mql5" / "Include"
    terminal_include = DEFAULT_MT5_MQL5_ROOT / "Include"
    if project_include.is_dir() and terminal_include.is_dir():
        shutil.copytree(project_include, terminal_include, dirs_exist_ok=True)

    job_id = uuid.uuid4().hex[:12]
    out_dir = PROJECT_ROOT / "tester_runs" / f"api_{job_id}"
    command = [
        sys.executable, str(runner), str(expert),
        "--symbol", payload.symbol,
        "--period", payload.period.upper(),
        "--from", payload.date_from,
        "--to", payload.date_to,
        "--model", str(payload.model),
        "--deposit", f"{payload.deposit:g}",
        "--currency", payload.currency,
        "--leverage", payload.leverage,
        "--delay-ms", str(payload.delay_ms),
        "--data-dir", str(DEFAULT_MT5_MQL5_ROOT.parent),
        "--out", str(out_dir),
    ]
    tester_inputs = {
        "InpUseControlFile": "false",
        "InpWriteStatusFile": "false",
        "InpEnableTrading": "true",
        "InpSymbols": payload.symbol,
    }
    tester_inputs.update(payload.inputs)
    for key, value in tester_inputs.items():
        command.extend(["--set", f"{key}={value}"])

    job = {
        "id": job_id,
        "status": "queued",
        "returncode": None,
        "output": "",
        "symbol": payload.symbol,
        "period": payload.period.upper(),
        "model": payload.model,
        "date_from": payload.date_from,
        "date_to": payload.date_to,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "finished_at": None,
        "report_dir": str(out_dir),
        "command": command,
    }
    with JOBS_LOCK:
        JOBS[job_id] = job
    thread = threading.Thread(target=run_backtest_job, args=(job_id, command), daemon=True)
    thread.start()
    return public_job(job)


@router.get("/jobs")
def list_jobs() -> list[dict]:
    with JOBS_LOCK:
        return [public_job(job) for job in sorted(JOBS.values(), key=lambda item: item["created_at"], reverse=True)]


@router.get("/jobs/{job_id}")
def get_job(job_id: str) -> dict:
    with JOBS_LOCK:
        job = JOBS.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="backtest job not found")
    return public_job(job)


@router.get("/reports")
def list_reports() -> list[dict]:
    return scan_reports()


@router.get("/report")
def get_report(path: str) -> dict:
    detail = report_detail(path)
    if detail is None:
        raise HTTPException(status_code=404, detail="tester report not found")
    return detail


@router.get("/report/file")
def get_report_file(path: str, name: str) -> FileResponse:
    target = report_file(path, name)
    if target is None:
        raise HTTPException(status_code=404, detail="report file not found")
    media_type = "image/png" if target.suffix.lower() == ".png" else "text/plain"
    return FileResponse(target, media_type=media_type)


@router.get("")
def backtest_capabilities() -> dict:
    return {
        "compile": "available",
        "strategy_tester": "available-as-background-jobs",
        "rule": "Backtests must use confirmed parameters, real ticks for verdicts, and journal validation.",
    }
