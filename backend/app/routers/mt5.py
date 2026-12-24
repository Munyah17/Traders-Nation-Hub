from pathlib import Path

from fastapi import APIRouter

from ..config import DEFAULT_MT5_MQL5_ROOT
from ..services.control_plane import file_state, read_status_file

router = APIRouter(prefix="/api/mt5", tags=["mt5"])


@router.get("/status")
def mt5_status() -> dict:
    root = DEFAULT_MT5_MQL5_ROOT
    return {
        "mql5_root": str(root),
        "mql5_root_exists": root.is_dir(),
        "metaeditor_exists": Path(r"C:\Program Files\MetaTrader 5\MetaEditor64.exe").is_file(),
        "terminal_exists": Path(r"C:\Program Files\MetaTrader 5\terminal64.exe").is_file(),
        "files": file_state(),
    }


@router.get("/ea-status")
def ea_status() -> dict:
    return read_status_file()
