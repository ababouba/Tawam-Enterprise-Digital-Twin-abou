#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
set -eu
: "${TAWAM_APP_PASSWORD:?TAWAM_APP_PASSWORD is required; generate .env first}"
psql -v ON_ERROR_STOP=1 --username "${POSTGRES_USER:-postgres}" --dbname "${POSTGRES_DB:-tawam}" \
  --set=app_password="$TAWAM_APP_PASSWORD" <<'SQL'
ALTER ROLE tawam_app WITH PASSWORD :'app_password';
SQL
