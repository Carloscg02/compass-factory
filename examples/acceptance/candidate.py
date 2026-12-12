"""Publish the built application without removing operator-owned files."""

import shutil
import sys
from pathlib import Path

build_dir, live_dir = map(Path, sys.argv[1:])
shutil.copyfile(build_dir / "revision.txt", live_dir / "revision.txt")
