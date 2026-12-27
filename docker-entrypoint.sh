#!/bin/sh
# Copyright (c) 2026 Stefan Koelle (https://stefankoelle.de)
# Licensed under the MIT License. See LICENSE file in project root for details.
set -e

PUID="${PUID:-1000}"
PGID="${PGID:-1000}"
umask "${UMASK:-0022}"

getent group app >/dev/null 2>&1 || groupadd -o -g "$PGID" app
id app >/dev/null 2>&1 || useradd -o -u "$PUID" -g "$PGID" -M -d /config -s /usr/sbin/nologin app

mkdir -p /config /archive /backup
chown -R "$PUID:$PGID" /config
chown "$PUID:$PGID" /backup || echo "WARNING: could not change owner of /backup to uid=$PUID gid=$PGID" >&2

if ! gosu app sh -c 'touch /archive/.write-test && rm -f /archive/.write-test' 2>/dev/null; then
  echo "WARNING: /archive is not writable for uid=$PUID gid=$PGID, downloads and moves will fail" >&2
fi

if ! gosu app sh -c 'touch /backup/.write-test && rm -f /backup/.write-test' 2>/dev/null; then
  echo "WARNING: /backup is not writable for uid=$PUID gid=$PGID, backups will fail" >&2
fi

exec gosu app "$@"
