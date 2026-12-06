"""Put the shared devloops_lib (skills/loop-shared/scripts) on sys.path for every test."""
import sys
from pathlib import Path

LIB_ROOT = Path(__file__).resolve().parent.parent / "skills" / "loop-shared" / "scripts"
if str(LIB_ROOT) not in sys.path:
    sys.path.insert(0, str(LIB_ROOT))
