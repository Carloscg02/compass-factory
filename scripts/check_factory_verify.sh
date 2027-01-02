#!/usr/bin/env bash
# Run from the Factory checkout before accepting orders on a new revision or image.
set -euo pipefail
image=${1:?Pass the Factory verification image name or digest}
cd "$(git rev-parse --show-toplevel)"
revision=$(git rev-parse --verify "${2:-HEAD}^{commit}")
printf 'Factory %s, verify %s\n' "$revision" "$image"
# No credential mounts, Docker socket, checkout writes, agent calls or network in the test.
git archive "$revision" | docker run --rm -i --network none --cap-drop ALL \
    --security-opt no-new-privileges:true --memory 2g --cpus 1 --pids-limit 256 \
    --shm-size 512m --workdir /workspace "$image" timeout -k 5 300 bash -ec '
    set -o pipefail
    tar -xf -
    export PYTHONPATH=src
    pytest --collect-only -q | tail -20
    pytest -q tests/test_mcp_bots.py::test_a_standard_client_finds_and_uses_the_tools
    compass --help >/dev/null
    cd web
    node -e "const {chromium} = require(\"@playwright/test\");
      chromium.launch().then(browser => browser.close())"
'
