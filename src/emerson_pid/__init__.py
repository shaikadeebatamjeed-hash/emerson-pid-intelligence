"""Emerson P&ID Intelligence application layer built on top of pidkg."""

from pathlib import Path
import sys

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
PIDKG_SCRIPTS_DIR = ROOT_DIR / "skills" / "pid-to-kg" / "scripts"

if str(PIDKG_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(PIDKG_SCRIPTS_DIR))
