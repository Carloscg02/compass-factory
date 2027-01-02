#!/usr/bin/env python3
"""Prepara, valida, activa y consulta la imagen de verificación con Harness fijado."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import stat
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "docker" / "compass-harness.json"
RECIPE = ROOT / "docker" / "Dockerfile.verify-harness"
DEFAULT_BASE = "compass-factory-verify-base:latest"
DEFAULT_IMAGE = "compass-factory-verify:latest"

REPOSITORY_RE = re.compile(
    r"https://github\.com/[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.-]*\.git"
)
SHA_RE = re.compile(r"[0-9a-f]{40}")
IMAGE_ID_RE = re.compile(r"sha256:[0-9a-f]{64}")
REF_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/:@-]*")
IMAGE_NOT_FOUND_RE = re.compile(
    r"(?:Error response from daemon: |Error: )?No such image: (?P<ref>\S.*)"
)

LABEL_INPUTS = "compass.verify.inputs"
LABEL_HARNESS = "compass.harness.sha"

SHORT_TIMEOUT = 15
DOWNLOAD_TIMEOUT = 60
BUILD_TIMEOUT = 240
FACTORY_CHECK_TIMEOUT = 300
HARNESS_CHECK_TIMEOUT = 60
OUTER_MARGIN = 15


def load_fixture(path: Path = FIXTURE) -> dict[str, str]:
    def reject_duplicates(pairs: list[tuple[str, object]]) -> dict[str, object]:
        result: dict[str, object] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate key in harness fixture")
            result[key] = value
        return result

    try:
        data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=reject_duplicates)
    except ValueError:
        raise
    except OSError as exc:
        raise ValueError(f"Cannot read harness fixture: {exc}") from exc
    if not isinstance(data, dict) or set(data) != {"repository", "sha"}:
        raise ValueError("Harness fixture must contain exactly repository and sha")
    repository = data["repository"]
    sha = data["sha"]
    if (
        not isinstance(repository, str)
        or ".." in repository
        or not REPOSITORY_RE.fullmatch(repository)
    ):
        raise ValueError("Invalid harness repository URL")
    if not isinstance(sha, str) or not SHA_RE.fullmatch(sha):
        raise ValueError("Invalid harness commit SHA")
    return {"repository": repository, "sha": sha}


def validate_ref(value: str) -> str:
    if not isinstance(value, str) or not REF_RE.fullmatch(value):
        raise ValueError(f"Invalid image reference: {value!r}")
    return value


def canonical_ref(value: str) -> str:
    name, separator, digest = value.partition("@")
    first, has_slash, rest = name.partition("/")
    if not has_slash or (first != "localhost" and "." not in first and ":" not in first):
        name = f"docker.io/library/{name}" if not has_slash else f"docker.io/{name}"
    else:
        if first == "index.docker.io":
            first = "docker.io"
        if first == "docker.io" and "/" not in rest:
            rest = f"library/{rest}"
        name = f"{first}/{rest}"
    if separator:
        return f"{name}@{digest}"
    slash = name.rfind("/")
    colon = name.rfind(":")
    return name if colon > slash else f"{name}:latest"


def image_previous(image: str) -> str:
    return f"{image_repository(image)}:previous"


def validate_image_pair(base: str, image: str) -> None:
    validate_ref(base)
    validate_ref(image)
    canonical_base = canonical_ref(base)
    canonical_image = canonical_ref(image)
    canonical_previous = canonical_ref(image_previous(image))
    if canonical_base == canonical_image:
        raise ValueError("base and image must be different image references")
    if canonical_base == canonical_previous:
        raise ValueError("base and previous must be different image references")
    if canonical_image == canonical_previous:
        raise ValueError("image and previous must be different image references")


def validate_revision(value: str) -> str:
    if not isinstance(value, str) or not SHA_RE.fullmatch(value):
        raise ValueError("Invalid Factory revision")
    return value


def load_recipe(root: Path = ROOT) -> bytes:
    try:
        return (root / "docker" / "Dockerfile.verify-harness").read_bytes()
    except OSError as exc:
        raise ValueError(f"Cannot read verification recipe: {exc}") from exc


def redact(text: str) -> str:
    for key in ("GH_TOKEN", "GITHUB_TOKEN"):
        secret = os.environ.get(key)
        if secret:
            text = text.replace(secret, "[redacted]")
    return text


def base_environment() -> dict[str, str]:
    return {
        "HOME": os.environ.get("HOME", str(Path.home())),
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "LANG": "C.UTF-8",
    }


def git_environment(*, tokens: bool) -> dict[str, str]:
    env = base_environment()
    env.update(
        {
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null",
        }
    )
    if tokens:
        for key in ("GH_TOKEN", "GITHUB_TOKEN"):
            if key in os.environ:
                env[key] = os.environ[key]
    return env


def docker_environment() -> dict[str, str]:
    host = os.environ.get("DOCKER_HOST")
    if host is not None:
        if (
            not host.startswith("unix://")
            or len(host) <= len("unix://")
            or any(character.isspace() for character in host)
        ):
            raise ValueError("DOCKER_HOST must be a unix:// socket")
    env = base_environment()
    if host is not None:
        env["DOCKER_HOST"] = host
    return env


def run_process(
    args: list[str],
    *,
    env: dict[str, str],
    timeout: float,
    cwd: Path | None = None,
    check: bool = True,
) -> subprocess.CompletedProcess[str]:
    try:
        process = subprocess.run(
            args,
            env=env,
            cwd=cwd,
            text=True,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"{args[0]} timed out after {timeout}s") from exc
    except OSError as exc:
        raise RuntimeError(f"Could not run {args[0]}: {exc}") from exc
    if check and process.returncode != 0:
        detail = redact((process.stderr or process.stdout or "").strip())
        raise RuntimeError(f"{args[0]} failed: {detail or f'exit {process.returncode}'}")
    return process


def download_harness(repository: str, sha: str, context: Path) -> Path:
    target = context / "compass-harness.tar"
    with tempfile.TemporaryDirectory(prefix="verify-harness-") as temporary:
        git_dir = Path(temporary) / "git"
        run_process(
            ["git", "init", "--quiet", str(git_dir)],
            env=git_environment(tokens=False),
            timeout=SHORT_TIMEOUT,
        )
        run_process(
            [
                "git",
                "-C",
                str(git_dir),
                "-c",
                "credential.helper=",
                "-c",
                "credential.helper=!gh auth git-credential",
                "fetch",
                "--quiet",
                "--depth",
                "1",
                "--no-tags",
                repository,
                sha,
            ],
            env=git_environment(tokens=True),
            timeout=DOWNLOAD_TIMEOUT,
        )
        fetched = run_process(
            ["git", "-C", str(git_dir), "rev-parse", "FETCH_HEAD"],
            env=git_environment(tokens=False),
            timeout=SHORT_TIMEOUT,
        ).stdout.strip()
        if fetched != sha:
            raise RuntimeError("Fetched commit does not match pinned SHA")
        run_process(
            ["git", "-C", str(git_dir), "cat-file", "-e", f"{sha}^{{commit}}"],
            env=git_environment(tokens=False),
            timeout=SHORT_TIMEOUT,
        )
        try:
            run_process(
                [
                    "git",
                    "-C",
                    str(git_dir),
                    "archive",
                    "--format=tar",
                    "--output",
                    str(target),
                    sha,
                ],
                env=git_environment(tokens=False),
                timeout=DOWNLOAD_TIMEOUT,
            )
        except BaseException:
            target.unlink(missing_ok=True)
            raise
    return target


@dataclass(frozen=True)
class ImageInfo:
    id: str
    user: str
    layers: tuple[str, ...]
    labels: dict[str, str]


class ImageNotFound(RuntimeError):
    pass


class Docker:
    def __init__(self) -> None:
        self.env = docker_environment()

    def run(
        self,
        *args: str,
        timeout: float | None = None,
        check: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        return run_process(
            ["docker", *args],
            env=self.env,
            timeout=SHORT_TIMEOUT if timeout is None else timeout,
            check=check,
        )

    def inspect(self, ref: str) -> ImageInfo:
        process = self.run("image", "inspect", ref, check=False)
        if process.returncode != 0:
            detail = redact((process.stderr or process.stdout or "").strip())
            match = IMAGE_NOT_FOUND_RE.fullmatch(detail)
            if match and match.group("ref") == ref:
                raise ImageNotFound(f"Image not found: {ref}")
            raise RuntimeError(f"Image not available: {ref}: {detail or process.returncode}")
        try:
            data = json.loads(process.stdout)
            if not isinstance(data, list) or len(data) != 1 or not isinstance(data[0], dict):
                raise ValueError("unexpected inspect payload")
            item = data[0]
            image_id = item["Id"]
            config = item.get("Config") or {}
            labels = config.get("Labels") or {}
            rootfs = item.get("RootFS") or {}
            layers = rootfs.get("Layers")
            if (
                not isinstance(image_id, str)
                or not image_id
                or not isinstance(labels, dict)
                or not all(isinstance(k, str) and isinstance(v, str) for k, v in labels.items())
                or not isinstance(layers, list)
                or not all(isinstance(layer, str) for layer in layers)
            ):
                raise ValueError("invalid inspect fields")
            user = config.get("User") or ""
            if not isinstance(user, str):
                raise ValueError("invalid user")
            return ImageInfo(
                id=image_id,
                user=user,
                layers=tuple(layers),
                labels=dict(labels),
            )
        except (KeyError, ValueError, TypeError) as exc:
            raise RuntimeError(f"Invalid docker inspect output for {ref}") from exc


def is_root_user(user: str) -> bool:
    first = user.strip().split(":", 1)[0]
    if first in {"", "root"}:
        return True
    return first.isdigit() and int(first) == 0


def validate_base(image: ImageInfo) -> None:
    if not image.user.strip() or is_root_user(image.user):
        raise ValueError("Base image must run as a non-root user")
    if LABEL_INPUTS in image.labels or LABEL_HARNESS in image.labels:
        raise ValueError("Base image must not be a derived verification image")


def validate_candidate(candidate: ImageInfo, base: ImageInfo, sha: str, inputs: str) -> None:
    if candidate.labels.get(LABEL_INPUTS) != inputs:
        raise ValueError("Candidate image inputs label does not match")
    if candidate.labels.get(LABEL_HARNESS) != sha:
        raise ValueError("Candidate image harness label does not match")
    if candidate.user.strip() != base.user.strip() or is_root_user(candidate.user):
        raise ValueError("Candidate image user does not match base image")
    base_layers = base.layers
    if (
        len(candidate.layers) < len(base_layers)
        or candidate.layers[: len(base_layers)] != base_layers
    ):
        raise ValueError("Candidate image layers do not start with inspected base layers")


def image_inputs(sha: str, base_id: str, recipe: bytes) -> str:
    digest = hashlib.sha256()
    for part in (
        b"harness\n",
        sha.encode("ascii") + b"\n",
        b"base\n",
        base_id.encode("utf-8") + b"\n",
        b"recipe\n",
        recipe,
    ):
        digest.update(len(part).to_bytes(8, "big"))
        digest.update(part)
    return digest.hexdigest()


def image_repository(image: str) -> str:
    slash = image.rfind("/")
    colon = image.rfind(":")
    if colon > slash:
        return image[:colon]
    return image


def emit_output(process: subprocess.CompletedProcess[str]) -> None:
    text = "\n".join(
        part.strip() for part in (process.stdout, process.stderr) if part and part.strip()
    )
    if text:
        print(redact(text), file=sys.stderr)


def prepared_check_script(root: Path) -> Path:
    script = root / "scripts" / "check_factory_verify.sh"
    try:
        mode = os.lstat(script).st_mode
    except OSError as exc:
        raise ValueError(f"Prepared release lacks {script}: {exc}") from exc
    if not stat.S_ISREG(mode):
        raise ValueError(f"Prepared release check script must be a regular file: {script}")
    return script


def run_factory_check(
    docker: Docker, image_id: str, revision: str, repo: Path, root: Path = ROOT
) -> None:
    script = prepared_check_script(root)
    process = run_process(
        ["bash", str(script), image_id, revision],
        env=docker.env,
        timeout=FACTORY_CHECK_TIMEOUT + OUTER_MARGIN,
        cwd=repo,
        check=False,
    )
    emit_output(process)
    if process.returncode != 0:
        detail = redact((process.stderr or process.stdout or "").strip())
        raise RuntimeError(f"Factory verification failed: {detail or process.returncode}")


HARNESS_CHECK = """set -o pipefail
test "$(command -v compass)" = /opt/verify-venv/bin/compass
/opt/verify-venv/bin/python - <<'CHECK'
import pathlib
import compass_harness
path = pathlib.Path(compass_harness.__file__).resolve()
assert str(path).startswith("/opt/verify-venv/"), path
CHECK
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
cd "$tmp"
compass init --apply
compass check
"""


def run_harness_check(docker: Docker, image_id: str) -> None:
    process = docker.run(
        "run",
        "--rm",
        "--network",
        "none",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges:true",
        "--memory",
        "2g",
        "--cpus",
        "1",
        "--pids-limit",
        "256",
        "--shm-size",
        "512m",
        "--user",
        f"{os.getuid()}:{os.getgid()}",
        image_id,
        "timeout",
        "-k",
        "5",
        str(HARNESS_CHECK_TIMEOUT),
        "bash",
        "-ec",
        HARNESS_CHECK,
        timeout=HARNESS_CHECK_TIMEOUT + OUTER_MARGIN,
        check=False,
    )
    emit_output(process)
    if process.returncode != 0:
        detail = redact((process.stderr or process.stdout or "").strip())
        raise RuntimeError(f"Harness verification failed: {detail or process.returncode}")


def remove_tag(docker: Docker, ref: str, description: str) -> bool:
    try:
        removal = docker.run("image", "rm", ref, check=False)
    except Exception as exc:
        print(
            f"warning: could not remove {description}: {redact(str(exc))}",
            file=sys.stderr,
        )
        return False
    if removal.returncode != 0:
        detail = redact((removal.stderr or removal.stdout or "").strip())
        print(
            f"warning: could not remove {description}: {detail or removal.returncode}",
            file=sys.stderr,
        )
        return False
    return True


def prepare(revision: str, repo: str, base: str, image: str, root: Path = ROOT) -> str:
    fixture = load_fixture(root / "docker" / "compass-harness.json")
    validate_revision(revision)
    validate_image_pair(base, image)
    recipe = load_recipe(root)
    repo_path = Path(repo)
    if not repo_path.is_dir():
        raise ValueError(f"Invalid Factory clone: {repo}")
    prepared_check_script(root)

    docker = Docker()
    base_image = docker.inspect(base)
    validate_base(base_image)
    sha = fixture["sha"]
    inputs = image_inputs(sha, base_image.id, recipe)
    repository = image_repository(image)
    final = f"{repository}:harness-{sha[:12]}-{inputs[:12]}"
    candidate = (
        f"{repository}:candidate-{inputs[:12]}-{os.getpid()}-{secrets.token_hex(6)}"
    )

    try:
        existing = docker.inspect(final)
    except ImageNotFound:
        existing = None
    if existing is not None:
        if (
            existing.labels.get(LABEL_INPUTS) == inputs
            and existing.labels.get(LABEL_HARNESS) == sha
        ):
            return existing.id
        raise ValueError(
            f"Existing verification image {final} has mismatched labels; "
            "inspect or remove it before retrying"
        )

    promoted = False
    candidate_created = False
    try:
        with tempfile.TemporaryDirectory(prefix="verify-context-") as temporary:
            context = Path(temporary)
            download_harness(fixture["repository"], sha, context)
            build = docker.run(
                "build",
                "--pull=false",
                "--file",
                str(root / "docker" / "Dockerfile.verify-harness"),
                "--tag",
                candidate,
                "--label",
                f"{LABEL_INPUTS}={inputs}",
                "--label",
                f"{LABEL_HARNESS}={sha}",
                "--build-arg",
                f"BASE_IMAGE={base}",
                "--build-arg",
                f"RUNNER_USER={base_image.user}",
                str(context),
                timeout=BUILD_TIMEOUT,
                check=False,
            )
            emit_output(build)
            if build.returncode != 0:
                detail = redact((build.stderr or build.stdout or "").strip())
                raise RuntimeError(f"Image build failed: {detail or build.returncode}")
        candidate_created = True
        candidate_image = docker.inspect(candidate)
        validate_candidate(candidate_image, base_image, sha, inputs)
        run_factory_check(docker, candidate_image.id, revision, repo_path, root)
        run_harness_check(docker, candidate_image.id)
        docker.run("tag", candidate_image.id, final)
        promoted = True
        if remove_tag(docker, candidate, "candidate tag"):
            candidate_created = False
        return candidate_image.id
    except BaseException:
        if candidate_created and not promoted:
            if remove_tag(docker, candidate, "candidate tag"):
                candidate_created = False
        raise


def activate(image_id: str, image: str) -> None:
    if not IMAGE_ID_RE.fullmatch(image_id):
        raise ValueError("Invalid image ID")
    validate_ref(image)
    if canonical_ref(image) == canonical_ref(image_previous(image)):
        raise ValueError("image and previous must be different image references")
    docker = Docker()
    target = docker.inspect(image_id)
    active = docker.inspect(image)
    if target.id == active.id:
        return
    previous = image_previous(image)
    docker.run("tag", active.id, previous)
    docker.run("tag", target.id, image)


def status(base: str, image: str, root: Path = ROOT) -> int:
    fixture = load_fixture(root / "docker" / "compass-harness.json")
    validate_image_pair(base, image)
    recipe = load_recipe(root)
    print(f"pinned: {fixture['sha']}")
    try:
        docker = Docker()
        base_image = docker.inspect(base)
        validate_base(base_image)
        expected = image_inputs(fixture["sha"], base_image.id, recipe)
    except Exception as exc:
        print(f"error: {redact(str(exc))}", file=sys.stderr)
        return 1
    try:
        active = docker.inspect(image)
    except Exception as exc:
        print("active: none")
        print("expected inputs: " + expected)
        print("active inputs: none")
        print("status: unavailable")
        print(f"error: {redact(str(exc))}", file=sys.stderr)
        return 1
    active_sha = active.labels.get(LABEL_HARNESS)
    active_inputs = active.labels.get(LABEL_INPUTS)
    print(f"active: {active_sha or 'none'}")
    print(f"expected inputs: {expected}")
    print(f"active inputs: {active_inputs or 'none'}")
    if active_sha == fixture["sha"] and active_inputs == expected:
        print("status: up-to-date")
        return 0
    print("status: drift")
    return 3


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="verify_image.py")
    commands = parser.add_subparsers(dest="command", required=True)

    prepare_parser = commands.add_parser("prepare")
    prepare_parser.add_argument("--revision", required=True)
    prepare_parser.add_argument("--repo", required=True)
    prepare_parser.add_argument("--base", default=DEFAULT_BASE)
    prepare_parser.add_argument("--image", default=DEFAULT_IMAGE)

    activate_parser = commands.add_parser("activate")
    activate_parser.add_argument("image_id")
    activate_parser.add_argument("--image", default=DEFAULT_IMAGE)

    status_parser = commands.add_parser("status")
    status_parser.add_argument("--base", default=DEFAULT_BASE)
    status_parser.add_argument("--image", default=DEFAULT_IMAGE)

    args = parser.parse_args(argv)
    try:
        if args.command == "prepare":
            print(prepare(args.revision, args.repo, args.base, args.image))
        elif args.command == "activate":
            activate(args.image_id, args.image)
        else:
            return status(args.base, args.image)
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
