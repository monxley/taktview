#!/bin/sh
set -eu

mkdir -p /app/data /app/models

CONFIG_PATH="${TAKTVIEW_CONFIG:-/app/data/config.yaml}"
if [ ! -f "$CONFIG_PATH" ]; then
  cp /app/config.example.yaml "$CONFIG_PATH"
fi

export TAKTVIEW_CONFIG="$CONFIG_PATH"
exec python -m taktview
