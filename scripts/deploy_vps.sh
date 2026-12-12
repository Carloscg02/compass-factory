#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SOURCE_DIR="${SOURCE_DIR:-$(cd "$SCRIPT_DIR/.." && pwd)}"
REMOTE_SCRIPT="${REMOTE_SCRIPT:-$SCRIPT_DIR/vps_remote_deploy.sh}"

DEPLOY_SHA="${DEPLOY_SHA:-unknown}"
VPS_HOST="${VPS_HOST:?VPS_HOST is required}"
VPS_USER="${VPS_USER:?VPS_USER is required}"
VPS_PORT="${VPS_PORT:-22}"
DEPLOY_SSH_KEY_FILE="${DEPLOY_SSH_KEY_FILE:?DEPLOY_SSH_KEY_FILE is required}"
DEPLOY_KNOWN_HOSTS_FILE="${DEPLOY_KNOWN_HOSTS_FILE:?DEPLOY_KNOWN_HOSTS_FILE is required}"

DEPLOY_SRC_DIR="${DEPLOY_SRC_DIR:-/home/factory/src/compass-factory}"
DEPLOY_VENV_PYTHON="${DEPLOY_VENV_PYTHON:-/home/factory/.venv/bin/python}"
DEPLOY_REPO_DIR="${DEPLOY_REPO_DIR:-/home/factory/repos/compass-factory}"
DEPLOY_OWNER="${DEPLOY_OWNER:-factory}"
DEPLOY_HEALTH_URL="${DEPLOY_HEALTH_URL:-http://127.0.0.1:8787/api/health}"
DEPLOY_SYSTEMD_SCOPE="${DEPLOY_SYSTEMD_SCOPE:-system}"
DEPLOY_AS_OWNER="${DEPLOY_AS_OWNER:-0}"
DEPLOY_STATE_DIR="${DEPLOY_STATE_DIR:-}"
DEPLOY_SERVICES="${DEPLOY_SERVICES:-}"
RSYNC_OPTIONS=()
REMOTE_PREFIX=""
if [[ "$DEPLOY_SYSTEMD_SCOPE" == user ]]; then
  : "${DEPLOY_SERVICES:?Set dedicated user units}"
  : "${DEPLOY_STATE_DIR:?Set dedicated user state}"
  if [[ "$DEPLOY_SRC_DIR" == /home/factory/src/compass-factory ||
        "$DEPLOY_REPO_DIR" == /home/factory/repos/compass-factory ||
        "$DEPLOY_VENV_PYTHON" == /home/factory/.venv/bin/python ]]; then
    echo "Dedicated runtime, clone and Python required for user services" >&2
    exit 1
  fi
elif [[ "$DEPLOY_SYSTEMD_SCOPE" != system ]]; then
  echo "Unsupported service scope" >&2
  exit 1
fi
if [[ "$DEPLOY_AS_OWNER" == 1 ]]; then
  [[ "$DEPLOY_OWNER" =~ ^[a-z_][a-z_0-9-]*$ ]] || exit 1
  RSYNC_OPTIONS+=("--rsync-path=sudo -n -Hu $DEPLOY_OWNER rsync")
  REMOTE_PREFIX="sudo -n -Hu $DEPLOY_OWNER "
fi


log() {
  printf '[deploy] sha=%s %s\n' "$DEPLOY_SHA" "$1"
}

if [[ ! -f "$SOURCE_DIR/web/dist/index.html" ]]; then
  log "stage=preflight result=failed reason=missing web/dist/index.html" >&2
  exit 1
fi

if [[ ! -f "$REMOTE_SCRIPT" ]]; then
  log "stage=preflight result=failed reason=missing remote script" >&2
  exit 1
fi

SSH_OPTS=(
  -i "$DEPLOY_SSH_KEY_FILE"
  -o "UserKnownHostsFile=$DEPLOY_KNOWN_HOSTS_FILE"
  -o "StrictHostKeyChecking=yes"
  -o "BatchMode=yes"
  -p "$VPS_PORT"
)

SSH_CMD="ssh -i $(printf '%q' "$DEPLOY_SSH_KEY_FILE") -o UserKnownHostsFile=$(printf '%q' "$DEPLOY_KNOWN_HOSTS_FILE") -o StrictHostKeyChecking=yes -o BatchMode=yes -p $(printf '%q' "$VPS_PORT")"

log "stage=sync status=starting"
if ! rsync -az --delete "${RSYNC_OPTIONS[@]}" \
  --exclude='.git' \
  --exclude='.git/' \
  --exclude='node_modules/' \
  --exclude='web/node_modules/' \
  --exclude='.venv/' \
  --exclude='.env' \
  --exclude='.env.*' \
  --exclude='factory.yaml' \
  --exclude='data/' \
  --exclude='factory.db*' \
  --exclude='.worktrees/' \
  --exclude='worktrees/' \
  --exclude='artifacts/' \
  --exclude='__pycache__/' \
  --exclude='*.pyc' \
  --exclude='.pytest_cache/' \
  --exclude='.ruff_cache/' \
  -e "$SSH_CMD" \
  "${SOURCE_DIR%/}/" "${VPS_USER}@${VPS_HOST}:${DEPLOY_SRC_DIR%/}/"; then
  log "stage=sync result=failed" >&2
  exit 1
fi
log "stage=sync result=ok"

REMOTE_ENV_CMD="${REMOTE_PREFIX}env DEPLOY_SYSTEMD_SCOPE=$(printf '%q' "$DEPLOY_SYSTEMD_SCOPE") DEPLOY_SERVICES=$(printf '%q' "$DEPLOY_SERVICES") DEPLOY_STATE_DIR=$(printf '%q' "$DEPLOY_STATE_DIR") DEPLOY_SHA=$(printf '%q' "$DEPLOY_SHA") DEPLOY_SRC_DIR=$(printf '%q' "$DEPLOY_SRC_DIR") DEPLOY_VENV_PYTHON=$(printf '%q' "$DEPLOY_VENV_PYTHON") DEPLOY_REPO_DIR=$(printf '%q' "$DEPLOY_REPO_DIR") DEPLOY_OWNER=$(printf '%q' "$DEPLOY_OWNER") DEPLOY_HEALTH_URL=$(printf '%q' "$DEPLOY_HEALTH_URL") bash -s"

log "stage=remote_deploy status=starting"
if ! ssh "${SSH_OPTS[@]}" "${VPS_USER}@${VPS_HOST}" "$REMOTE_ENV_CMD" < "$REMOTE_SCRIPT"; then
  log "stage=remote_deploy result=failed" >&2
  exit 1
fi
log "stage=remote_deploy result=ok"
