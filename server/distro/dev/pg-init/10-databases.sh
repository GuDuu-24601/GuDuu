#!/bin/sh
# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
# 開發庫初始化：Synapse 需要 C 排序規則；三套服務各用獨立角色與庫。密碼來自 .state/postgres.env。
set -eu
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" <<EOSQL
CREATE ROLE synapse LOGIN PASSWORD '${SYNAPSE_DB_PASSWORD}';
CREATE DATABASE synapse OWNER synapse ENCODING 'UTF8' LC_COLLATE 'C' LC_CTYPE 'C' TEMPLATE template0;
CREATE ROLE mas LOGIN PASSWORD '${MAS_DB_PASSWORD}';
CREATE DATABASE mas OWNER mas;
CREATE ROLE identity LOGIN PASSWORD '${IDENTITY_DB_PASSWORD}';
CREATE DATABASE identity OWNER identity;
EOSQL
