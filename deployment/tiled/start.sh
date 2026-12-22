#!/bin/sh
# Tiled's start in the setup's compose project (deployment/compose.yaml,
# service tiled): the server's own secrets, made at the first start, then
# Tiled itself.
#
# server.env holds TILED_SECRET_KEY (signs Tiled's session tokens) and
# TILED_ADMIN_PASSWORD (the one admin login, which only the key job uses). It
# is written next to Tiled's storage, mode 0600, if it does not exist, and is
# never rewritten: a new secret key would end every session, a new password
# would lock the key job out. Nobody is shown either. Only this container and
# the key job (tiled-keys) mount the folder.
#
# POSIX sh and Python only: the Tiled image has no openssl or curl.
# Usage: start.sh <storage folder> <config file>
set -eu
STORAGE="${1:?usage: start.sh <storage folder> <config file>}"
CONFIG="${2:?usage: start.sh <storage folder> <config file>}"
ENV_FILE="$STORAGE/server.env"

if [ ! -e "$ENV_FILE" ]; then
  (
    umask 077
    python -c 'import secrets
print("TILED_SECRET_KEY=" + secrets.token_hex(32))
print("TILED_ADMIN_PASSWORD=" + secrets.token_hex(24))' > "$ENV_FILE.new"
    mv "$ENV_FILE.new" "$ENV_FILE"
  )
  echo "start.sh: made $ENV_FILE (the server's secret key and admin password)"
fi

# Read, not sourced: the file's two values, nothing it might say besides.
TILED_SECRET_KEY="$(sed -n 's/^TILED_SECRET_KEY=//p' "$ENV_FILE")"
TILED_ADMIN_PASSWORD="$(sed -n 's/^TILED_ADMIN_PASSWORD=//p' "$ENV_FILE")"
: "${TILED_SECRET_KEY:?$ENV_FILE has no TILED_SECRET_KEY}"
: "${TILED_ADMIN_PASSWORD:?$ENV_FILE has no TILED_ADMIN_PASSWORD}"
export TILED_SECRET_KEY TILED_ADMIN_PASSWORD

mkdir -p "$STORAGE/data"
exec tiled serve config "$CONFIG" --host 0.0.0.0 --port 8000
