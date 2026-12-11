import os
from pathlib import Path

import pytest

from kode_ebpx import create_app
from kode_ebpx.config import TestConfig
from kode_ebpx.extensions import db
from kode_ebpx.seed import init_database

CAOUTCHOUC = Path(__file__).resolve().parent.parent / "modeles" / "caoutchouc_naturel.xlsx"


class Cfg(TestConfig):
    MODELES_DIR = os.environ.get("KODE_MODELES_DIR", str(CAOUTCHOUC.parent))


@pytest.fixture
def app():
    app = create_app(Cfg)
    with app.app_context():
        init_database()
        yield app
        db.session.remove()
        db.drop_all()


@pytest.fixture
def client(app):
    return app.test_client()


def login(client, username="admin", password="admin1234"):
    return client.post("/connexion", data={"username": username, "password": password}, follow_redirects=True)


@pytest.fixture
def admin(client):
    r = login(client)
    assert r.status_code == 200
    return client
