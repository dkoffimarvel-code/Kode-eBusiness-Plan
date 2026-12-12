#!/usr/bin/env sh
# Lancement de l'ERP Kode eBPx (Linux / macOS) — base PostgreSQL, voir config.env
cd "$(dirname "$0")"
[ -f config.env ] || [ -n "$DATABASE_URL" ] || { echo "Copiez config.env.exemple en config.env (connexion PostgreSQL)."; exit 1; }
[ -d .venv ] || { python3 -m venv .venv && .venv/bin/pip install -r requirements.txt; }
echo "ERP Kode eBPx : http://127.0.0.1:5000  (compte admin / admin1234)"
exec .venv/bin/python -m waitress --listen=127.0.0.1:5000 run:app
