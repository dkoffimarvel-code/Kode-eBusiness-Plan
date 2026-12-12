@echo off
REM Lancement de l'ERP Kode eBPx sous Windows (base PostgreSQL)
cd /d %~dp0
if not exist config.env (
  echo.
  echo Fichier config.env absent : copiez config.env.exemple en config.env
  echo et renseignez la connexion PostgreSQL. Voir docs\INSTALLATION_WINDOWS.md
  pause
  exit /b 1
)
if not exist .venv (
  echo Installation des dependances...
  py -3 -m venv .venv || python -m venv .venv
  .venv\Scripts\python -m pip install -r requirements.txt || (pause & exit /b 1)
)
echo ERP Kode eBPx : http://127.0.0.1:5000  (compte admin / admin1234)
start "" http://127.0.0.1:5000
.venv\Scripts\python -m waitress --listen=127.0.0.1:5000 run:app
pause
