"""Parité EUR/USD liée au taux de référence de la BCE."""
from datetime import date

from kode_ebpx import ecb
from kode_ebpx.extensions import db
from kode_ebpx.models import BusinessPlan
from kode_ebpx.services import compute

from .test_app import _create_client, _generic

XML = b"""<?xml version="1.0" encoding="UTF-8"?>
<gesmes:Envelope xmlns:gesmes="http://www.gesmes.org/xml/2002-08-01" xmlns="http://www.ecb.int/vocabulary/2002-08-01/eurofxref">
<gesmes:subject>Reference rates</gesmes:subject>
<Cube><Cube time='2026-12-11'><Cube currency='USD' rate='1.0907'/><Cube currency='GBP' rate='0.8312'/></Cube></Cube>
</gesmes:Envelope>"""

CSV = b"""KEY,FREQ,CURRENCY,CURRENCY_DENOM,EXR_TYPE,EXR_SUFFIX,TIME_PERIOD,OBS_VALUE
EXR.D.USD.EUR.SP00.A,D,USD,EUR,SP00,A,2026-12-11,1.0907
"""


def test_parse_ecb_formats():
    assert ecb.parse_daily_xml(XML) == (date(2026, 12, 11), {"USD": 1.0907, "GBP": 0.8312})
    assert ecb.parse_data_api_csv(CSV) == (date(2026, 12, 11), {"USD": 1.0907})


def _link_generic():
    t = _generic().active_template
    cfg = t.config
    cfg["market_links"] = [{"ref": "Hypothèses!C16", "source": "BCE", "pair": "EUR/USD", "inverse": True,
                            "label": "Test"}]
    t.config = cfg
    db.session.commit()


def test_linked_cell_follows_ecb(admin, monkeypatch):
    _link_generic()
    _create_client(admin)
    bp = BusinessPlan.query.one()
    # aucun taux encore : valeur du modèle
    assert compute(bp)[1][("Hypothèses", "C16")] == 0.08
    ecb.store(date(2026, 12, 10), {"USD": 1.10})
    assert abs(compute(bp)[1][("Hypothèses", "C16")] - 1 / 1.10) < 1e-12
    # nouvelle publication : prise en compte sans rien faire
    monkeypatch.setattr(ecb, "_get", lambda url, timeout=20: XML)
    r = admin.post("/parametres/bce", follow_redirects=True)
    assert "11/12/2026" in r.get_data(as_text=True)
    assert abs(compute(bp)[1][("Hypothèses", "C16")] - 1 / 1.0907) < 1e-12
    page = admin.get(f"/bp/{bp.id}/feuille/Hypothèses").get_data(as_text=True)
    assert "BCE 11/12" in page and "lnk" in page
    # une saisie l'emporte ; vider la cellule revient au taux BCE
    admin.post(f"/bp/{bp.id}/feuille/Hypothèses", data={"c_C16": "0,9"})
    assert compute(bp)[1][("Hypothèses", "C16")] == 0.9
    admin.post(f"/bp/{bp.id}/feuille/Hypothèses", data={"c_C16": ""})
    db.session.refresh(bp)
    assert abs(compute(bp)[1][("Hypothèses", "C16")] - 1 / 1.0907) < 1e-12
    # à la validation, le taux du jour est figé
    admin.post(f"/bp/{bp.id}/statut", data={"status": "valide"})
    db.session.refresh(bp)
    ecb.store(date(2026, 12, 14), {"USD": 1.20})
    assert abs(compute(bp)[1][("Hypothèses", "C16")] - 1 / 1.0907) < 1e-12


def test_ecb_unreachable(admin, monkeypatch):
    def boom(url, timeout=20):
        raise OSError("réseau coupé")

    monkeypatch.setattr(ecb, "_get", boom)
    r = admin.post("/parametres/bce", follow_redirects=True).get_data(as_text=True)
    assert "injoignable" in r
    assert "Aucun taux BCE" in admin.get("/parametres").get_data(as_text=True)


def test_caoutchouc_template_linked(app):
    from kode_ebpx.models import Domain

    dom = Domain.query.filter_by(code="CAOUTCHOUC").one()
    if dom.active_template is None:  # classeur absent (dépôt public)
        return
    assert dom.active_template.config["market_links"][0]["ref"] == "Hypothèses!C10"
