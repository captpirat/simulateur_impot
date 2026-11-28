#!/bin/sh
# Démarre en root uniquement pour donner /data à l'utilisateur PUID:PGID,
# puis lance l'application sans privilèges.
set -e
PUID="${PUID:-1000}"
PGID="${PGID:-1000}"
if [ "$(id -u)" = "0" ]; then
  mkdir -p /data
  chown -R "$PUID:$PGID" /data
  exec setpriv --reuid="$PUID" --regid="$PGID" --clear-groups "$@"
fi
exec "$@"
