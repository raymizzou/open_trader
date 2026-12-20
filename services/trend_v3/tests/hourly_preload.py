"""Load the real hourly CLI once in the multiprocessing forkserver."""

import os
import runpy
import sys
import traceback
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
except BaseException:
    Path(ready).with_name("error").write_text(traceback.format_exc(), encoding="utf-8")
    Path(ready).write_bytes(b"0")
else:
    Path(ready).write_bytes(b"1")
