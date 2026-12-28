import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = PROJECT_ROOT / "backend"
DATA_DIR = Path(os.environ.get("MONEYMORE_DATA_DIR", str(BACKEND_ROOT / "data")))
DATABASE_PATH = Path(os.environ.get("MONEYMORE_DATABASE_PATH", str(DATA_DIR / "moneymore.db")))
DEFAULT_MT5_MQL5_ROOT = Path(r"C:\Program Files\MetaTrader 5\MQL5")
DEFAULT_MT5_FILES = DEFAULT_MT5_MQL5_ROOT / "Files"
CONTROL_FILE_NAME = "MoneyMore_control.csv"
STATUS_FILE_NAME = "MoneyMore_status.json"
