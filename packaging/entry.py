"""Run the bundled core without loading user or system Python packages."""
import os
import sys
from pathlib import Path

root = Path(__file__).resolve().parent
sys.path.insert(0, str(root / "vendor"))
os.environ["UNSQL_BUNDLED_ENTRY"] = str(root / "entry.py")

from unsql.cli import main

raise SystemExit(main())
