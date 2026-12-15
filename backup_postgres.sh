#!/usr/bin/env sh
set -eu
: "${DATABASE_URL:?Set DATABASE_URL before running this backup}"
BACKUP_DIR="${BACKUP_DIR:-./backups}"
mkdir -p "$BACKUP_DIR"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
FILE="$BACKUP_DIR/business-saas-$STAMP.dump"
pg_dump --format=custom --no-owner --no-acl "$DATABASE_URL" --file="$FILE"
echo "PostgreSQL backup created: $FILE"
echo "Copy this file to encrypted off-site storage and test restores regularly."
