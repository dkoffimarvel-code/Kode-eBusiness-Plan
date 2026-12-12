"""Configuration de l'ERP Kode eBPx.

Base de données : **PostgreSQL**. Les paramètres se lisent, par ordre de priorité,
dans les variables d'environnement puis dans le fichier ``config.env`` à la racine
du projet (modèle : ``config.env.exemple``) :

    DATABASE_URL=postgresql+psycopg://kode:motdepasse@localhost:5432/kode_ebpx

ou, à défaut de DATABASE_URL, PG_HOST / PG_PORT / PG_DB / PG_USER / PG_PASSWORD.
SQLite reste possible pour un essai rapide : DATABASE_URL=sqlite:///kode_ebpx.db
"""
import os
from pathlib import Path
from urllib.parse import quote_plus

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_env_file(path: Path):
    """Charge un fichier clé=valeur sans écraser les variables déjà définies."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_env_file(Path(os.environ.get("KODE_CONFIG_FILE", BASE_DIR / "config.env")))


def database_url() -> str:
    url = os.environ.get("DATABASE_URL")
    if url:
        # Heroku & co. fournissent postgres:// ; SQLAlchemy attend postgresql+psycopg://
        if url.startswith("postgres://"):
            url = "postgresql+psycopg://" + url[len("postgres://"):]
        elif url.startswith("postgresql://"):
            url = "postgresql+psycopg://" + url[len("postgresql://"):]
        return url
    user = os.environ.get("PG_USER", "kode")
    pw = quote_plus(os.environ.get("PG_PASSWORD", "kode"))
    host = os.environ.get("PG_HOST", "localhost")
    port = os.environ.get("PG_PORT", "5432")
    name = os.environ.get("PG_DB", "kode_ebpx")
    return f"postgresql+psycopg://{user}:{pw}@{host}:{port}/{name}"


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY", "changez-moi-en-production")
    SQLALCHEMY_DATABASE_URI = database_url()
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True}
    MAX_CONTENT_LENGTH = 50 * 1024 * 1024  # import de modèles Excel
    # Dossier des modèles Excel prédéfinis chargés à l'initialisation
    MODELES_DIR = os.environ.get("KODE_MODELES_DIR", str(BASE_DIR / "modeles"))
    # Compte administrateur créé au premier démarrage (modifiable ensuite dans l'ERP)
    ADMIN_USERNAME = os.environ.get("KODE_ADMIN_USERNAME", "admin")
    ADMIN_PASSWORD = os.environ.get("KODE_ADMIN_PASSWORD", "admin1234")
    WTF_CSRF_TIME_LIMIT = None
    # Taux de référence BCE : intervalle d'interrogation en minutes (0 = désactivé)
    ECB_SYNC_MINUTES = float(os.environ.get("KODE_BCE_MINUTES", "30"))


class TestConfig(Config):
    """Tests : base PostgreSQL de test si TEST_DATABASE_URL est défini, sinon SQLite en mémoire."""

    TESTING = True
    SQLALCHEMY_DATABASE_URI = os.environ.get("TEST_DATABASE_URL", "sqlite://")
    WTF_CSRF_ENABLED = False
    SECRET_KEY = "test"
    ECB_SYNC_MINUTES = 0
