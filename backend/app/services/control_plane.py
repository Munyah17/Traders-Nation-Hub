import json
import os
import tempfile
from pathlib import Path

from ..config import CONTROL_FILE_NAME, DEFAULT_MT5_FILES, STATUS_FILE_NAME


def files_root() -> Path:
    return Path(os.environ.get("MT5_FILES_ROOT", str(DEFAULT_MT5_FILES)))


def control_path(name: str = CONTROL_FILE_NAME, root: Path | None = None) -> Path:
    return (root or files_root()) / name


def status_path(name: str = STATUS_FILE_NAME, root: Path | None = None) -> Path:
    return (root or files_root()) / name


def root_for_data_path(data_path: str) -> Path:
    if not data_path:
        return files_root()
    path = Path(data_path)
    if path.name.lower() == "files":
        return path
    if (path / "MQL5" / "Files").is_dir() or path.name.lower() != "mql5":
        return path / "MQL5" / "Files"
    return path / "Files"


def write_control_file(
    *,
    enabled: bool,
    kill_switch: bool,
    risk_multiplier: float,
    news_block: bool,
    max_positions: int,
    ai_bias: str,
    symbols: list[str],
    risk_percent: float | None = None,
    max_spread_points: int | None = None,
    name: str = CONTROL_FILE_NAME,
    root: Path | None = None,
) -> Path:
    root = root or files_root()
    root.mkdir(parents=True, exist_ok=True)
    values = [
        ("enabled", "1" if enabled else "0"),
        ("kill_switch", "1" if kill_switch else "0"),
        ("risk_multiplier", f"{max(0.0, min(1.0, risk_multiplier)):.2f}"),
        ("news_block", "1" if news_block else "0"),
        ("max_positions", str(max(0, max_positions))),
        ("ai_bias", ai_bias.replace(",", " ").replace("\n", " ")[:40]),
        ("symbols", "|".join(s.replace("|", " ").strip() for s in symbols if s.strip())),
    ]
    if risk_percent is not None:
        values.append(("risk_percent", f"{max(0.0, min(5.0, risk_percent)):.2f}"))
    if max_spread_points is not None:
        values.append(("max_spread_points", str(max(0, max_spread_points))))
    content = "".join(f"{key},{value}\n" for key, value in values)
    target = control_path(name, root)
    fd, temp_name = tempfile.mkstemp(prefix=target.name, dir=root)
    try:
        with os.fdopen(fd, "w", encoding="ascii", newline="") as handle:
            handle.write(content)
        os.replace(temp_name, target)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)
    return target


def read_status_file(name: str = STATUS_FILE_NAME, root: Path | None = None) -> dict:
    target = status_path(name, root)
    if not target.is_file():
        return {"available": False, "path": str(target), "message": "EA status file not found"}
    try:
        return {"available": True, "path": str(target), **json.loads(target.read_text(encoding="utf-8"))}
    except (OSError, ValueError) as exc:
        return {"available": False, "path": str(target), "message": str(exc)}


def file_state() -> dict:
    control = control_path()
    status = status_path()
    return {
        "files_root": str(files_root()),
        "control_file": str(control),
        "control_exists": control.is_file(),
        "status_file": str(status),
        "status_exists": status.is_file(),
        "status": read_status_file(),
    }
