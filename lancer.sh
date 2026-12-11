#!/usr/bin/env sh
# Lancement de l'ERP Kode eBPx (Linux / macOS)
cd "$(dirname "$0")"
[ -d .venv ] || { python3 -m venv .venv && .venv/bin/pip install -r requirements.txt; }
echo "ERP Kode eBPx : http://127.0.0.1:5000  (compte admin / admin1234)"
exec .venv/bin/python -m waitress --listen=127.0.0.1:5000 run:app
