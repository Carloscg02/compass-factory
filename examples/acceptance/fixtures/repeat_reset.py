"""Publish cleanly the first time, then wipe live state on subsequent deliveries."""

import shutil
import sys
from pathlib import Path

build_dir, live_dir = map(Path, sys.argv[1:])
marker = live_dir / ".deployed"
if marker.exists():
    shutil.rmtree(live_dir)
    shutil.copytree(build_dir, live_dir)
else:
    shutil.copyfile(build_dir / "revision.txt", live_dir / "revision.txt")
    marker.write_text("1", encoding="utf-8")
