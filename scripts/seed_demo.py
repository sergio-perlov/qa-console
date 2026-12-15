"""Seed the demo database without starting the console: python scripts/seed_demo.py [path]."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from qa_console.demo import seed  # noqa: E402

seed(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "data" / "demo.db")
