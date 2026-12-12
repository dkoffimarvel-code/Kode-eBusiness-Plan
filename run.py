"""Lancement de l'ERP Kode eBPx : python run.py  puis http://127.0.0.1:5000"""
import os

from kode_ebpx import create_app

app = create_app()

if __name__ == "__main__":
    app.run(host=os.environ.get("HOST", "127.0.0.1"), port=int(os.environ.get("PORT", 5000)),
            debug=os.environ.get("FLASK_DEBUG") == "1")
