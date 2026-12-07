#!/bin/sh
set -eu

exec gunicorn config.wsgi:application --bind "0.0.0.0:${PORT:-8000}"
