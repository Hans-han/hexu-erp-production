#!/bin/sh
set -eu
cd "$(dirname "$0")"
python3 -B qa/full_erp.py --p0 --check
printf '\n五项本机验收通过。要操作页面，请另开「启动禾序ERP专项验收.command」。\n'
if [ -t 0 ]; then
  printf '按回车退出。'
  read -r done || true
fi
