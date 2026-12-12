"""Publish the new build by wiping the entire live directory first."""

import shutil
import sys
from pathlib import Path

build_dir, live_dir = map(Path, sys.argv[1:])
shutil.rmtree(live_dir)
shutil.copytree(build_dir, live_dir)
