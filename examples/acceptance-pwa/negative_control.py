"""Automate the missing-JavaScript negative control against a disposable PWA build."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory


def prepare_missing_js_candidate(source_dist: Path, target_dir: Path) -> Path:
    """Copy a built dist directory to target_dir and strip its JS assets without mutating source."""
    resolved_src = source_dist.resolve()
    resolved_dst = target_dir.resolve()
    if not resolved_src.is_dir():
        raise FileNotFoundError(f"Source dist directory does not exist: {resolved_src}")
    if resolved_src == resolved_dst or resolved_dst.is_relative_to(resolved_src):
        raise ValueError("Target directory must be outside the source dist directory.")
    if resolved_dst.exists():
        shutil.rmtree(resolved_dst)
    shutil.copytree(resolved_src, resolved_dst)
    assets_dir = resolved_dst / "assets"
    if assets_dir.exists():
        shutil.rmtree(assets_dir)
    for js_file in resolved_dst.glob("*.js"):
        js_file.unlink()
    return resolved_dst


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run positive and missing-JS negative controls via factory evals."
    )
    parser.add_argument("--dist", type=Path, default=Path("web/dist"))
    parser.add_argument("--probe", type=Path, default=Path("web/scripts/acceptance-pwa.mjs"))
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--title", default=None)
    args = parser.parse_args()

    pilot_dir = Path(__file__).resolve().parent
    env = dict(os.environ)
    env["KBAND_PROBE"] = str(args.probe.resolve())
    factory_bin = shutil.which("factory")
    if factory_bin:
        base_cmd = [factory_bin]
    else:
        src_dir = pilot_dir.parents[1] / "src"
        if src_dir.is_dir():
            existing_pp = env.get("PYTHONPATH", "")
            env["PYTHONPATH"] = (
                f"{src_dir}{os.pathsep}{existing_pp}" if existing_pp else str(src_dir)
            )
        base_cmd = [sys.executable, "-c", "from compass_factory.cli import app; app()"]

    def invoke_evals(candidate: Path) -> int:
        cmd = [
            *base_cmd,
            "evals",
            "--repo",
            str(pilot_dir),
            "--candidate",
            str(candidate),
            "--repeat",
            str(args.repeat),
            "--json",
        ]
        if args.title is not None:
            cmd.extend(["--title", args.title])
        return subprocess.run(cmd, env=env, check=False).returncode

    valid_rc = invoke_evals(args.dist.resolve())
    with TemporaryDirectory() as tmp:
        broken = prepare_missing_js_candidate(args.dist, Path(tmp) / "broken")
        broken_rc = invoke_evals(broken)

    if valid_rc != 0:
        print(f"Expected valid build to pass (exit 0), got {valid_rc}", file=sys.stderr)
        return 1
    if broken_rc != 1:
        print(
            f"Expected missing-JS candidate to fail functionally (exit 1), got {broken_rc}",
            file=sys.stderr,
        )
        return 1
    print("PWA positive (exit 0) and missing-JS negative (exit 1) controls verified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
