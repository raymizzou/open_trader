"""Load the real hourly CLI once in the multiprocessing forkserver."""

import os
import runpy
import sys
from pathlib import Path

ready = os.environ.get("_TREND_V3_HOURLY_READY")
if not ready:
    raise ImportError("hourly preload requires a prepared forkserver")

SCRIPT = (
    Path(__file__).resolve().parents[1]
    / ".agents/skills/trend-v3-daily-report/hourly_visual.py"
)
sys.path.insert(0, str(SCRIPT.parent))
sys.dont_write_bytecode = True
try:
    MAIN = runpy.run_path(str(SCRIPT))["main"]
    PID = os.getpid()
finally:
    # Signal that import finished. Each child verifies that the import succeeded.
    Path(ready).write_bytes(b"1")
