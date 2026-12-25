#!/bin/bash
# Puts the chat service on the server, switches it on in kband, and takes it away. Run as root.
#
#   chat.sh check                                    look only, change nothing
#   chat.sh install <git-url> <commit> alias=url...  or a newer commit, with the chat on or off
#   chat.sh login codex|claude                       give an agent its account without the browser
#   chat.sh on | off                                 show or hide the chat in kband
#   chat.sh remove [--with-threads]                  the conversations stay unless told otherwise
#
# It runs from /opt/kband-chat, owned by root, next to the three kband-chat units, bin/uv and
# bin/opencode (and opencode-config, when the server has no npm; and agents/, for those that use the
# account of the person). It never touches the worker, the task database, the proxy or the firewall.
#
# The account of the chat is not trusted: root never writes inside its folders, runs anything it
# could have changed, nor installs a unit from what it downloaded.
set -euo pipefail
umask 022
HERE=$(dirname "$(readlink -f "$0")")
cd /

NAME=kband-chat
ACCOUNT=kbandchat
BASE=/opt/kband-chat
DATA=/var/lib/kband-chat
SETTINGS=/etc/kband-chat.env
UNITS=/etc/systemd/system
DROPIN=$UNITS/compass-serve.service.d/70-chat.conf
DELIVERY=/var/lib/kband-delivery
CHAT=http://127.0.0.1:8788
KBAND=$(sed -n 's/^KBAND_BASE_URL=//p' /etc/kband-delivery.conf 2>/dev/null | tr -d '"' || true)
KBAND=${KBAND:-http://127.0.0.1:8787}
PUBLIC_URL='^https://[^[:space:]@]+$'
export PATH="$BASE/bin:$PATH"

die() { echo "ERROR: $*" >&2; exit 1; }
say() { echo "· $*"; }
code() { curl -s -o /dev/null -m 5 -w '%{http_code}' "$@" || true; }

# As the account of the chat, with nothing of root's: neither the environment, nor the terminal
# (a program could type orders into it), nor the locks (it could keep them for itself). Whatever
# it leaves running ends with it, also when the connection is lost.
as_chat() {
  unshare --pid --fork --kill-child runuser -u "$ACCOUNT" -- setsid -w env -i HOME="$DATA" PATH="$PATH" LANG=C.UTF-8 \
    GIT_TERMINAL_PROMPT=0 GIT_CONFIG_GLOBAL=/dev/null "$@" <"${INPUT:-/dev/null}" 8>&- 9>&-
}

answers() { # <expected code> <url>: wait up to WAIT seconds, half a minute by default
  for _ in $(seq "${WAIT:-30}"); do [ "$(code "$2")" = "$1" ] && return; sleep 1; done
  return 1
}

alone() { exec 8>/run/kband-chat.lock; flock -n 8 || die "ya hay otro chat.sh en marcha"; }

no_delivery() {
  # The lock of scripts/promote.py. While it is ours a delivery fails before changing anything,
  # and the timer tries again two minutes later.
  [ -d $DELIVERY ] || return 0
  exec 9>>$DELIVERY/lock
  flock -n 9 || say "esperando a que termine una entrega de kband (15 minutos como mucho)"
  flock -w "${LOCK_WAIT:-900}" 9 || die "hay una entrega de kband en curso; no se ha tocado nada"
  [ ! -e $DELIVERY/pending ] || die "hay una entrega de kband sin terminar; no se ha tocado nada"
}

check() {
  echo "Sistema:      $(uname -m), $(nproc) CPU, $(awk '/MemAvailable/{printf "%.1f GB libres", $2/1048576}' /proc/meminfo), disco $(df -h --output=avail / | tail -1 | tr -d ' ')"
  echo "DNS:          $(awk '/^nameserver/{printf "%s ", $2}' /etc/resolv.conf 2>/dev/null)(si empieza por 169.254 el agente no podría usarlo)"
  local tool
  for tool in git curl runuser flock ss openssl bwrap npm uv opencode; do echo "$(printf '%-13s' "$tool:") $(command -v $tool || echo no está)"; done
  echo "Servicios:    $(for s in compass-serve compass-worker compass-telegram $NAME kband-delivery; do printf '%s=%s ' "$s" "$(systemctl is-active $s 2>/dev/null || true)"; done)"
  echo "kband:        $KBAND responde $(code "$KBAND/api/health"); rutas del chat $(code "$KBAND/api/chat/status") (401 = las incluye)"
  echo "Puerto 8788:  $(ss -ltnH 'sport = :8788' | grep -q . && echo ocupado || echo libre)"
  echo "Usuario:      $(getent passwd $ACCOUNT || echo "$ACCOUNT no existe")"
  echo "Ya instalado: $(readlink $BASE/current 2>/dev/null || echo no); en kband: $([ -e "$DROPIN" ] && echo encendido || echo apagado)"
}

write_settings() { (umask 077; printf '%s\n' "$1" >$SETTINGS); }

start_chat() {
  # Earlier failures count against the limit of starts, also for a version that works.
  systemctl reset-failed $NAME.service 2>/dev/null || true
  systemctl daemon-reload && systemctl enable -q $NAME.service $NAME-repos.timer &&
    systemctl restart $NAME.service $NAME-repos.timer && answers 200 $CHAT/api/health
}

install_() {
  local url=${1:-} commit=${2:-} pair tool alias
  [[ $commit =~ ^[0-9a-f]{40}$ && $# -ge 3 ]] || die "uso: chat.sh install <git-url> <commit de 40 letras> alias=url..."
  shift 2
  [[ $url =~ $PUBLIC_URL ]] || die "se esperaba una dirección https sin credenciales"
  for pair in "$@"; do
    [[ ${pair%%=*} =~ ^[A-Za-z0-9_-]+$ && ${pair#*=} =~ $PUBLIC_URL ]] || die "se esperaba alias=https://…, sin credenciales"
  done
  for tool in git curl runuser setsid unshare flock ss openssl uv opencode; do command -v $tool >/dev/null || die "falta $tool (en el sistema o en $BASE/bin)"; done
  for tool in $NAME.service $NAME-repos.service $NAME-repos.timer; do [ -f "$HERE/$tool" ] || die "falta $HERE/$tool"; done
  alone
  ! ss -ltnH 'sport = :8788' | grep -q . || systemctl is-active -q $NAME || die "el puerto 8788 lo usa otro programa"

  getent passwd $ACCOUNT >/dev/null || useradd --system --user-group --home-dir $DATA --no-create-home --shell /usr/sbin/nologin $ACCOUNT
  # Only this folder is made by root. What is inside belongs to the account, links included.
  install -d -m 700 -o $ACCOUNT -g $ACCOUNT $DATA
  as_chat mkdir -p $DATA/data $DATA/repos
  install -d -m 755 $BASE $BASE/bin $BASE/releases $BASE/ready
  if ! command -v bwrap >/dev/null; then
    # Only the program, next to ours: no package is added to the system.
    rm -rf /opt/kband-chat/deb
    install -d -m 755 $BASE/deb
    (cd $BASE/deb && apt-get -q -o APT::Sandbox::User=root download bubblewrap >/dev/null && dpkg-deb -x bubblewrap*.deb x)
    install -m 755 $BASE/deb/x/usr/bin/bwrap $BASE/bin/bwrap
    rm -rf /opt/kband-chat/deb
    say "bwrap copiado en $BASE/bin"
  fi

  local release=$BASE/releases/$commit
  if [ ! -e "$BASE/ready/$commit" ]; then
    say "preparando la versión ${commit:0:7}"
    rm -rf "/opt/kband-chat/releases/${commit:?}"
    # Downloading and installing run other people's code: never as root.
    install -d -m 755 -o $ACCOUNT -g $ACCOUNT "$release"
    as_chat git clone -q "$url" "$release/src"
    as_chat git -C "$release/src" checkout -q --detach "$commit"
    as_chat HOME="$release" UV_PYTHON_INSTALL_DIR="$release/python" UV_NO_CACHE=1 UV_NO_CONFIG=1 nice -n 15 bash -euc '
      cd "$1"
      uv venv -q --python 3.12 "$1/venv"
      uv pip install -q --python "$1/venv/bin/python" -e "$1/src[web]"
      "$1/venv/bin/factory" chat-serve --help >/dev/null' _ "$release"
    # From here on the service cannot change its own code. The mark is where it never could write.
    chown -R root:root "$release"
    touch "$BASE/ready/$commit"
  fi

  local repos="" known
  for pair in "$@"; do
    alias=${pair%%=*}
    repos+=" --repo $alias=$DATA/repos/$alias"
    known=$(as_chat git -C "$DATA/repos/$alias" config --get remote.origin.url 2>/dev/null || true)
    if [ -z "$known" ]; then
      # With its name only once it is whole.
      as_chat rm -rf "$DATA/repos/.new" "$DATA/repos/$alias"
      as_chat git clone -q "${pair#*=}" "$DATA/repos/.new"
      as_chat mv -T "$DATA/repos/.new" "$DATA/repos/$alias"
    elif [ "$known" != "${pair#*=}" ]; then
      die "«$alias» ya es otro repositorio ($known). Para cambiarlo, borra antes $DATA/repos/$alias"
    fi
  done
  if [ -d $BASE/opencode-config ] && ! as_chat cmp -s $BASE/opencode-config/package.json $DATA/data/opencode-config/package.json; then
    as_chat rm -rf /var/lib/kband-chat/data/opencode-config
    as_chat cp -r $BASE/opencode-config $DATA/data/opencode-config
  fi

  local before="" settings_before="" token=""
  if [ -e $BASE/current ] && [ -e $SETTINGS ]; then
    before=$(readlink $BASE/current)
    settings_before=$(cat $SETTINGS)
  fi
  [ ! -e $SETTINGS ] || token=$(sed -n 's/^COMPASS_CHAT_TOKEN=//p' $SETTINGS)
  write_settings "COMPASS_CHAT_URL=$CHAT
COMPASS_CHAT_TOKEN=${token:-$(openssl rand -hex 32)}
CHAT_REPOS=\"${repos# }\""
  install -m 644 "$HERE"/$NAME.service "$HERE"/$NAME-repos.service "$HERE"/$NAME-repos.timer $UNITS/
  ln -sfn "$release" $BASE/current
  if ! start_chat; then
    if [ -n "$before" ]; then
      ln -sfn "$before" $BASE/current
      write_settings "$settings_before"
      start_chat || die "ni la versión nueva ni la anterior arrancan. kband sigue, sin chat. Mira: journalctl -u $NAME -n 40"
      die "la versión nueva no arranca: sigue la anterior. Mira: journalctl -u $NAME -n 40"
    fi
    systemctl disable -q --now $NAME-repos.timer $NAME.service || true
    rm -f /opt/kband-chat/current
    die "el chat no arranca y se ha parado. kband sigue igual. Mira: journalctl -u $NAME -n 40"
  fi
  say "el chat responde dentro del servidor. En kband está $([ -e "$DROPIN" ] && echo encendido || echo apagado)."
}

login() {
  local agent=${1:-} key=""
  [[ $agent =~ ^(codex|claude)$ ]] || die "uso: chat.sh login codex|claude"
  [ -L $BASE/current ] || die "el chat no está instalado"
  [ -e "$BASE/agents/$agent/claude" ] || [ -d "$BASE/agents/$agent/node_modules" ] || die "falta $BASE/agents/$agent (ver README.md)"
  alone
  if [ "$agent" = claude ]; then
    # Never as an argument: everybody in the server can read those.
    read -rsp "Clave de API de Claude Console (no se ve al pegarla; la suscripción se conecta desde el chat): " key; echo
  fi
  INPUT=<(printf '%s\n' "$key") as_chat "$(readlink -f $BASE/current)/venv/bin/factory" chat-login "$agent" \
    --data-dir $DATA/data --agents-dir $BASE/agents || die "«$agent» sigue sin cuenta"
  # It looks for the installed agents when it starts.
  ! systemctl is-active -q $NAME || start_chat || die "el chat no responde. Mira: journalctl -u $NAME -n 40"
  say "cada mensaje a «$agent» gasta una llamada de budget.chat_calls, que vale 0 si no se configura."
}

restart_kband() {
  systemctl reset-failed compass-serve.service 2>/dev/null || true
  systemctl daemon-reload && systemctl restart compass-serve.service && answers 200 "$KBAND/api/health"
}

hide() {
  rm -f /etc/systemd/system/compass-serve.service.d/70-chat.conf
  rmdir --ignore-fail-on-non-empty "$(dirname "$DROPIN")" 2>/dev/null || true
}

undo() { # Whatever stops `on` halfway, even a lost connection, leaves kband as it was.
  trap '' HUP INT TERM
  trap - EXIT
  hide
  if restart_kband; then
    echo "ERROR: no se pudo encender el chat: deshecho, kband funciona como antes" >&2 || true
  else
    echo "ERROR: kband no responde ni sin el chat. Mira: journalctl -u compass-serve -n 40" >&2 || true
  fi
  exit 1
}

on() {
  [ -L $BASE/current ] || die "el chat no está instalado"
  alone
  no_delivery
  systemctl reset-failed $NAME.service 2>/dev/null || true
  systemctl enable -q --now $NAME.service $NAME-repos.timer
  answers 200 $CHAT/api/health || die "el chat no responde; kband no se ha tocado"
  [ "$(code "$KBAND/api/chat/status")" = 401 ] || die "esta versión de kband no incluye el chat"
  trap '' PIPE
  trap undo EXIT
  trap 'exit 1' HUP INT TERM
  install -d -m 755 "$(dirname "$DROPIN")"
  printf '# Chat de kband. Lo pone y lo quita deploy/chat.sh.\n[Service]\nEnvironmentFile=%s\n' $SETTINGS >"$DROPIN"
  restart_kband || exit 1
  trap - EXIT HUP INT TERM
  say "chat encendido. Entra en kband: el espacio Chat aparece en el menú."
}

off() {
  alone
  no_delivery
  hide
  # Always, even if there was nothing to hide: an earlier `off` may have stopped right here.
  restart_kband || die "kband no responde. Mira: journalctl -u compass-serve -n 40"
  systemctl disable -q --now $NAME-repos.timer $NAME.service 2>/dev/null || true
  systemctl stop $NAME-repos.service 2>/dev/null || true
  say "chat apagado; kband funciona sin él. Los hilos siguen en $DATA/data."
}

remove() {
  off
  rm -f /etc/systemd/system/kband-chat.service /etc/systemd/system/kband-chat-repos.service \
    /etc/systemd/system/kband-chat-repos.timer /etc/kband-chat.env
  systemctl daemon-reload
  rm -rf /opt/kband-chat/current /opt/kband-chat/ready /opt/kband-chat/releases
  if [ "${1:-}" = --with-threads ]; then
    ! getent passwd $ACCOUNT >/dev/null || pkill -KILL -u $ACCOUNT || true
    rm -rf /var/lib/kband-chat
    ! getent passwd $ACCOUNT >/dev/null || userdel $ACCOUNT
    say "retirado. Queda $BASE, por si quieres volver a instalarlo"
  else
    say "retirado. Quedan $BASE, la cuenta $ACCOUNT y los hilos en $DATA"
  fi
}

[ "$(id -u)" = 0 ] || die "hace falta root"
case "${1:-}" in
  check | on | off) "$1" ;;
  install) shift; install_ "$@" ;;
  login) shift; login "$@" ;;
  remove) shift; remove "$@" ;;
  *) sed -n '2,9p' "$HERE/chat.sh"; exit 2 ;;
esac
