#!/bin/sh
set -eu

exec python -m scripts.backup "$@"
