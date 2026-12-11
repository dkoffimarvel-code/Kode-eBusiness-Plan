@echo off
REM Lancement de l'ERP Kode eBPx sous Windows
cd /d %~dp0
if not exist .venv (
  py -3 -m venv .venv
  .venv\Scripts\python -m pip install -r requirements.txt
)
echo ERP Kode eBPx : http://127.0.0.1:5000  (compte admin / admin1234)
start "" http://127.0.0.1:5000
.venv\Scripts\python -m waitress --listen=127.0.0.1:5000 run:app
