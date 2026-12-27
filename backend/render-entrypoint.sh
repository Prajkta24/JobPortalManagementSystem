#!/bin/sh
set -eu

install -d /var/data/jobentry/media \
    /var/data/jobentry/quarantine \
    /var/data/jobentry/clamav
chown jobentry:jobentry \
    /var/data/jobentry/media \
    /var/data/jobentry/quarantine \
    /var/data/jobentry/clamav
chmod 0700 /var/data/jobentry/media /var/data/jobentry/quarantine
chmod 0750 /var/data/jobentry/clamav

exec gosu jobentry python /app/render_start.py
