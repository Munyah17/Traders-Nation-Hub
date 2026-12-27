from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from ..services.broker_audit import audit_runs, import_broker_audit, latest_broker_audit

router = APIRouter(prefix="/api/broker-audit", tags=["broker-audit"])


class ImportAuditRequest(BaseModel):
    path: str | None = None
    allow_partial: bool = False


@router.get("/latest")
def latest_audit() -> dict:
    return latest_broker_audit()


@router.get("/runs")
def list_audit_runs() -> list[dict]:
    return audit_runs()


@router.post("/import")
def import_audit(payload: ImportAuditRequest | None = None) -> dict:
    try:
        return import_broker_audit(payload.path if payload else None, allow_partial=bool(payload and payload.allow_partial))
    except (FileNotFoundError, ValueError, OSError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
