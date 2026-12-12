"""Stage the build but leave the live route pointed at the old version."""

import shutil
import sys
from pathlib import Path

build_dir, live_dir = map(Path, sys.argv[1:])
shutil.copyfile(build_dir / "revision.txt", live_dir / "revision.next")
