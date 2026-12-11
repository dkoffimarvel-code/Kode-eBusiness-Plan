"""Configuration de l'ERP Kode eBPx.

Base de données : SQLite par défaut (fichier ``instance/kode_ebpx.db``).
Pour PostgreSQL, définir la variable d'environnement ``DATABASE_URL``, p. ex. :
    DATABASE_URL=postgresql+psycopg://kode:motdepasse@localhost:5432/kode_ebpx
"""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY", "changez-moi-en-production")
    SQLALCHEMY_DATABASE_URI = os.environ.get(
        "DATABASE_URL", "sqlite:///" + str(BASE_DIR / "instance" / "kode_ebpx.db")
    )
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True}
    MAX_CONTENT_LENGTH = 50 * 1024 * 1024  # import de modèles Excel
    # Dossier des modèles Excel prédéfinis chargés à l'initialisation
    MODELES_DIR = os.environ.get("KODE_MODELES_DIR", str(BASE_DIR / "modeles"))
    # Compte administrateur créé au premier démarrage (modifiable ensuite dans l'ERP)
    ADMIN_USERNAME = os.environ.get("KODE_ADMIN_USERNAME", "admin")
    ADMIN_PASSWORD = os.environ.get("KODE_ADMIN_PASSWORD", "admin1234")
    WTF_CSRF_TIME_LIMIT = None


class TestConfig(Config):
    TESTING = True
    SQLALCHEMY_DATABASE_URI = "sqlite://"
    WTF_CSRF_ENABLED = False
    SECRET_KEY = "test"
