"""Automate the missing-JavaScript negative control against a disposable PWA build."""

from __future__ import annotations

import argparse
import json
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
    # Never replace an existing directory. Keep styles, fonts and other assets
    # identical so that JavaScript is the only variable in the comparison.
    shutil.copytree(resolved_src, resolved_dst, ignore=shutil.ignore_patterns("*.js", "*.mjs"))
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

    expected_ids = ["mobile-login"]
    if args.title is None or "[eval:session-evidence]" in args.title:
        expected_ids.append("session-evidence")

    def invoke_evals(candidate: Path, expected: str) -> bool:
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
        result = subprocess.run(cmd, env=env, check=False, stdout=subprocess.PIPE, text=True)
        print(result.stdout, end="")
        if result.returncode != (0 if expected == "pass" else 1):
            return False
        # Exit 1 only guarantees that at least one check failed in one attempt.
        try:
            data = json.loads(result.stdout)
            receipts = [data] if args.repeat == 1 else data
            return len(receipts) == args.repeat and all(
                receipt["status"] == expected
                and [item["id"] for item in receipt["results"]] == expected_ids
                and all(
                    item["status"] == expected
                    and (
                        expected == "pass"
                        or item["reason"] == "Observed stdout did not match the expected output."
                    )
                    for item in receipt["results"]
                )
                for receipt in receipts
            )
        except (json.JSONDecodeError, KeyError, TypeError):
            return False

    if not invoke_evals(args.dist.resolve(), "pass"):
        print("Expected every scenario to pass on the valid build.", file=sys.stderr)
        return 1
    with TemporaryDirectory() as tmp:
        broken = prepare_missing_js_candidate(args.dist, Path(tmp) / "broken")
        if not invoke_evals(broken, "fail"):
            print("Expected every scenario to detect missing JavaScript.", file=sys.stderr)
            return 1
    print("PWA positive (exit 0) and missing-JS negative (exit 1) controls verified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
