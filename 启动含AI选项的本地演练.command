#!/bin/sh
set -eu
cd "$(dirname "$0")"
exec python3 -B qa/full_erp.py --allow-models --open
