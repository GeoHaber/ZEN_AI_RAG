"""Stop the ZEN_AI_RAG Hub on :8002 -- only if this repo started it (owned-PID registry)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from utils import kill_process_by_port  # noqa: E402

print("killed:", kill_process_by_port(8002))
