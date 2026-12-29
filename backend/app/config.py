import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = PROJECT_ROOT / "backend"
# Vercel functions run on a read-only filesystem except /tmp; the sqlite store
# is ephemeral there. Set MONEYMORE_DATA_DIR (e.g. to a mounted volume) to persist.
_default_data_dir = Path("/tmp/moneymore-data") if os.environ.get("VERCEL") else BACKEND_ROOT / "data"
DATA_DIR = Path(os.environ.get("MONEYMORE_DATA_DIR", str(_default_data_dir)))
DATABASE_PATH = Path(os.environ.get("MONEYMORE_DATABASE_PATH", str(DATA_DIR / "moneymore.db")))
DEFAULT_MT5_MQL5_ROOT = Path(r"C:\Program Files\MetaTrader 5\MQL5")
DEFAULT_MT5_FILES = DEFAULT_MT5_MQL5_ROOT / "Files"
CONTROL_FILE_NAME = "MoneyMore_control.csv"
STATUS_FILE_NAME = "MoneyMore_status.json"
