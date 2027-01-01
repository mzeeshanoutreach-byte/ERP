#!/bin/sh
set -eu

: "${MYSQL_DATABASE:?MYSQL_DATABASE must be set for schema initialization}"
: "${MYSQL_ROOT_PASSWORD:?MYSQL_ROOT_PASSWORD must be set for schema initialization}"

mysql --protocol=socket \
  --user=root \
  --password="${MYSQL_ROOT_PASSWORD}" \
  "${MYSQL_DATABASE}" < /tmp/erp-schema.sql
