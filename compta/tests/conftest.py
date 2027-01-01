import os
import sys
import tempfile
from pathlib import Path

tmp = tempfile.mkdtemp()
os.environ.update(DATA_DIR=tmp, NO_SCHEDULER="1", COOKIE_SECURE="0", SECRET_KEY="test",
                  HISTORY_START="2026-01-01", GEMINI_API_KEY="")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
