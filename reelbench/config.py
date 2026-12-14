"""Connection settings. Every value can be overridden with an environment variable.

The defaults match docker-compose.yml, which binds both servers to 127.0.0.1
with lab-only passwords. Do not reuse them anywhere else.
"""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("REELBENCH_DATA", ROOT / "data"))
RESULTS_DIR = Path(os.environ.get("REELBENCH_RESULTS", ROOT / "results"))

SQLITE_PATH = Path(os.environ.get("SQLITE_PATH", DATA_DIR / "reelbench.sqlite"))

DATABASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql://reelbench:reelbench@127.0.0.1:55432/reelbench"
)
PG_SCHEMA = os.environ.get("PG_SCHEMA", "reelbench")

MONGODB_URI = os.environ.get(
    "MONGODB_URI", "mongodb://reelbench:reelbench@127.0.0.1:57017/?authSource=admin"
)
MONGODB_DATABASE = os.environ.get("MONGODB_DATABASE", "reelbench")

ENGINES = ("sqlite", "postgres", "mongo_ref", "mongo_embed")
ENGINE_LABELS = {
    "sqlite": "SQLite",
    "postgres": "PostgreSQL",
    "mongo_ref": "MongoDB (referenced)",
    "mongo_embed": "MongoDB (embedded)",
    "mongo_ref_alt": "MongoDB (referenced, ratings first)",
}
