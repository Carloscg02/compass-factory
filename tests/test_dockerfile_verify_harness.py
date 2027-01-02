from __future__ import annotations

import re
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
RECIPE = PROJECT_ROOT / "docker" / "Dockerfile.verify-harness"


def test_fine_recipe_contract() -> None:
    assert RECIPE.is_file(), "docker/Dockerfile.verify-harness must exist"
    content = RECIPE.read_text(encoding="utf-8")

    assert re.search(r"^ARG\s+BASE_IMAGE=compass-factory-verify-base:latest\s*$", content, re.M)
    froms = re.findall(r"^FROM\s+(.+)$", content, re.MULTILINE)
    assert froms == ["${BASE_IMAGE}"]
    args = re.findall(r"^ARG\s+([A-Za-z_][A-Za-z0-9_]*)", content, re.MULTILINE)
    assert args == ["BASE_IMAGE", "RUNNER_USER"]
    assert not re.search(r"^ENV\s", content, re.MULTILINE)

    flat = content.replace("\\\n", " ")
    assert "USER root" in flat
    assert "ADD compass-harness.tar /tmp/compass-harness/" in flat
    assert (
        "/opt/verify-venv/bin/python -m pip install --no-cache-dir --no-deps --force-reinstall "
        "/tmp/compass-harness" in flat
    )
    assert "rm -rf /tmp/compass-harness" in flat
    assert "/opt/verify-venv/bin/python -m pip check" in flat
    assert "/opt/verify-venv/bin/compass --help >/dev/null" in flat

    user_directives = re.findall(r"^USER\s+(.+)$", content, re.MULTILINE)
    assert user_directives == ["root", "${RUNNER_USER}"]
    final_user = user_directives[-1].strip().lower()
    assert final_user not in {"root", "0", "0:0"}

    for forbidden in (
        "apt-get",
        "apt ",
        "node",
        "npm",
        "chromium",
        "playwright",
        "curl ",
        "wget ",
        "useradd",
        "groupadd",
        "GH_TOKEN",
        "GITHUB_TOKEN",
        "TOKEN",
        "SECRET",
        ".env",
        "docker.sock",
    ):
        assert forbidden.lower() not in content.lower(), forbidden
