#!/bin/bash
# Local acceptance: no deployment, no upstream writes; Chrome uses disposable users.
set -euo pipefail
cd "$(dirname "$0")/.."
scratch=$(mktemp -d "${TMPDIR:-/tmp}/hexu-gate.XXXXXX")
trap 'rm -rf "$scratch"' EXIT

export PYTHONDONTWRITEBYTECODE=1
cat > "$scratch/sitecustomize.py" <<'PY'
import ipaddress
import socket
import sys

def loopback(host):
    if host in ("localhost", "127.0.0.1", "::1"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False

def protect(event, args):
    if event in ("socket.connect", "socket.bind", "socket.sendto"):
        sock, address = args
        if sock.family in (socket.AF_INET, socket.AF_INET6) and not loopback(address[0]):
            raise PermissionError("The ERP acceptance gate only permits loopback")
    if event in ("socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr"):
        if args[0] is not None and not loopback(args[0]):
            raise PermissionError("The ERP acceptance gate blocks upstream DNS")

sys.addaudithook(protect)
PY
export PYTHONPATH="$scratch${PYTHONPATH:+:$PYTHONPATH}"
python3 -m unittest \
  test_jackyun_sync test_local_wms test_trade test_inventory_plan test_sales_proofs \
  test_local_operations test_local_stats test_local_sales_export test_sales_scope \
  test_local_platform_after test_local_purchase_evidence test_purchase_flow_evidence test_source_calibration test_invoice_need \
  test_invoice_requests test_sales_finance test_invoice_corrections test_invoice_batch test_sales_crosscheck
(cd ui-preview && npm test && npm run build -- --outDir "$scratch/web")
python3 -m qa.full_ledger_flow
python3 -m qa.three_roles_local "$scratch/web"
