#!/usr/bin/env bash
set -euo pipefail

export PATH="$PATH:$HOME/.local/bin"
DEPLOY_SHA="${DEPLOY_SHA:-unknown}"
DEPLOY_SRC_DIR="${DEPLOY_SRC_DIR:-/home/factory/src/compass-factory}"
DEPLOY_VENV_PYTHON="${DEPLOY_VENV_PYTHON:-/home/factory/.venv/bin/python}"
DEPLOY_REPO_DIR="${DEPLOY_REPO_DIR:-/home/factory/repos/compass-factory}"
DEPLOY_STATE_DIR="${DEPLOY_STATE_DIR:-/home/factory/.cache/compass-factory}"
DEPLOY_OWNER="${DEPLOY_OWNER:-factory}"
DEPLOY_HEALTH_URL="${DEPLOY_HEALTH_URL:-http://127.0.0.1:8787/api/health}"
DEPLOY_HEALTH_TIMEOUT_SEC="${DEPLOY_HEALTH_TIMEOUT_SEC:-30}"
DEPLOY_HEALTH_INTERVAL_SEC="${DEPLOY_HEALTH_INTERVAL_SEC:-1}"
DEPLOY_SERVICES="${DEPLOY_SERVICES:-compass-serve.service compass-worker.service compass-telegram.service}"
DEPLOY_SKIP_CHOWN="${DEPLOY_SKIP_CHOWN:-0}"

log() {
  printf '[vps-deploy] sha=%s %s\n' "$DEPLOY_SHA" "$1"
}

# The SSH account may start in a directory that the runtime owner cannot enter.
cd -- "$DEPLOY_SRC_DIR" || {
  log "stage=ownership result=failed reason=runtime_directory_unavailable" >&2
  exit 1
}

# 1. Ensure ownership of runtime source directory
if [[ "$DEPLOY_SKIP_CHOWN" != "1" ]]; then
  log "stage=ownership status=starting"
  CURRENT_USER="$(id -un)"
  if [[ "$(id -u)" -eq 0 ]]; then
    if ! chown -R "${DEPLOY_OWNER}:${DEPLOY_OWNER}" "$DEPLOY_SRC_DIR"; then
      log "stage=ownership result=failed reason=chown_failed" >&2
      exit 1
    fi
  elif [[ "$CURRENT_USER" != "$DEPLOY_OWNER" ]]; then
    if command -v sudo >/dev/null 2>&1 && sudo -n true 2>/dev/null; then
      if ! sudo -n chown -R "${DEPLOY_OWNER}:${DEPLOY_OWNER}" "$DEPLOY_SRC_DIR"; then
        log "stage=ownership result=failed reason=sudo_chown_failed" >&2
        exit 1
      fi
    fi
  fi

  if ! WRONG_OWNER="$(find "$DEPLOY_SRC_DIR" ! -user "$DEPLOY_OWNER" -print -quit)"; then
    log "stage=ownership result=failed reason=ownership_check_error" >&2
    exit 1
  fi
  if [[ -n "$WRONG_OWNER" ]]; then
    log "stage=ownership result=failed reason=wrong_owner path=${WRONG_OWNER}" >&2
    exit 1
  fi
  log "stage=ownership result=ok"
fi

# 2. Sync Python dependencies only when pyproject.toml changed or no prior success marker exists
PYPROJECT_FILE="$DEPLOY_SRC_DIR/pyproject.toml"
HASH_FILE="$DEPLOY_STATE_DIR/pyproject.toml.sha256"

if [[ ! -f "$PYPROJECT_FILE" ]]; then
  log "stage=deps result=failed reason=missing_pyproject" >&2
  exit 1
fi

CURRENT_HASH="$(sha256sum "$PYPROJECT_FILE" | awk '{print $1}')"
PREVIOUS_HASH=""
if [[ -f "$HASH_FILE" ]]; then
  PREVIOUS_HASH="$(cat "$HASH_FILE")"
fi

if [[ "$CURRENT_HASH" != "$PREVIOUS_HASH" ]]; then
  log "stage=deps status=installing"
  if ! uv pip install --python "$DEPLOY_VENV_PYTHON" -e "${DEPLOY_SRC_DIR}[web]"; then
    log "stage=deps result=failed" >&2
    exit 1
  fi
  mkdir -p "$DEPLOY_STATE_DIR"
  printf '%s\n' "$CURRENT_HASH" > "$HASH_FILE"
  log "stage=deps result=ok"
else
  log "stage=deps result=skipped reason=unchanged"
fi

# 3. Fast-forward working clone only when on master with a clean tree
if [[ -d "$DEPLOY_REPO_DIR/.git" ]]; then
  if ! CURRENT_BRANCH="$(git -C "$DEPLOY_REPO_DIR" rev-parse --abbrev-ref HEAD)"; then
    log "stage=git_pull result=failed reason=git_branch_error" >&2
    exit 1
  fi
  if [[ "$CURRENT_BRANCH" != "master" ]]; then
    log "stage=git_pull result=skipped reason=branch_${CURRENT_BRANCH}"
  else
    if ! GIT_STATUS="$(git -C "$DEPLOY_REPO_DIR" status --porcelain --untracked-files=normal)"; then
      log "stage=git_pull result=failed reason=git_status_error" >&2
      exit 1
    fi
    if [[ -n "$GIT_STATUS" ]]; then
      log "stage=git_pull result=skipped reason=dirty_working_tree"
    else
      log "stage=git_pull status=starting"
      if ! git -C "$DEPLOY_REPO_DIR" pull --ff-only origin master; then
        log "stage=git_pull result=failed" >&2
        exit 1
      fi
      log "stage=git_pull result=ok"
    fi
  fi
else
  log "stage=git_pull result=skipped reason=missing_repo"
fi

# 4. Restart systemd services and verify all are active
read -r -a SERVICES <<< "$DEPLOY_SERVICES"
log "stage=systemd_restart status=starting"
if [[ "${DEPLOY_SYSTEMD_SCOPE:-system}" == user ]]; then
  export XDG_RUNTIME_DIR="/run/user/$(id -u)"
  SYSTEMCTL=(systemctl --user)
  "${SYSTEMCTL[@]}" restart "${SERVICES[@]}" || {
    log "stage=systemd_restart result=failed" >&2
    exit 1
  }
elif [[ "$(id -u)" -eq 0 ]]; then
  SYSTEMCTL=(systemctl)
  if ! "${SYSTEMCTL[@]}" restart "${SERVICES[@]}"; then
    log "stage=systemd_restart result=failed" >&2
    exit 1
  fi
elif command -v sudo >/dev/null 2>&1 && (sudo -n true 2>/dev/null || sudo -n systemctl --version >/dev/null 2>&1); then
  SYSTEMCTL=(sudo -n systemctl)
  if ! "${SYSTEMCTL[@]}" restart "${SERVICES[@]}"; then
    log "stage=systemd_restart result=failed" >&2
    exit 1
  fi
elif command -v sudo >/dev/null 2>&1 && sudo -n systemctl restart "${SERVICES[@]}" 2>/dev/null; then
  SYSTEMCTL=(sudo -n systemctl)
else
  SYSTEMCTL=(systemctl)
  if ! "${SYSTEMCTL[@]}" restart "${SERVICES[@]}"; then
    log "stage=systemd_restart result=failed" >&2
    exit 1
  fi
fi

for svc in "${SERVICES[@]}"; do
  if ! "${SYSTEMCTL[@]}" is-active --quiet "$svc"; then
    log "stage=systemd_verify result=failed service=${svc}" >&2
    exit 1
  fi
done
log "stage=systemd_restart result=ok"

# 5. Verify /api/health returns HTTP 200 and {"status":"ok"} within bounded timeout
log "stage=health_check status=starting url=${DEPLOY_HEALTH_URL}"
DEADLINE=$(( $(date +%s) + DEPLOY_HEALTH_TIMEOUT_SEC ))
HEALTH_OK=0

while true; do
  NOW="$(date +%s)"
  REMAINING=$(( DEADLINE - NOW ))
  if [[ "$REMAINING" -le 0 ]]; then
    break
  fi

  CURL_EXIT=0
  RAW_RESPONSE="$(curl --max-time "$REMAINING" -sS -w '\n%{http_code}' "$DEPLOY_HEALTH_URL" 2>/dev/null)" || CURL_EXIT=$?
  HTTP_CODE="$(printf '%s\n' "$RAW_RESPONSE" | tail -n1)"
  BODY="$(printf '%s\n' "$RAW_RESPONSE" | sed '$d')"

  if [[ "$CURL_EXIT" -eq 0 && "$HTTP_CODE" == "200" ]] && python3 -c 'import json, sys; data = json.loads(sys.argv[1]); sys.exit(0 if data.get("status") == "ok" else 1)' "$BODY" 2>/dev/null; then
    HEALTH_OK=1
    break
  fi

  if [[ "$(date +%s)" -ge "$DEADLINE" ]]; then
    break
  fi
  sleep "$DEPLOY_HEALTH_INTERVAL_SEC"
done

if [[ "$HEALTH_OK" -ne 1 ]]; then
  log "stage=health_check result=failed" >&2
  exit 1
fi

log "stage=health_check result=ok"
