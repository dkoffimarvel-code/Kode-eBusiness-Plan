"""Lignes et champs ajoutés dans un onglet d'un business plan."""
import io

import openpyxl

from kode_ebpx.engine.structure import apply_ops, shift_formula, shift_rows_in_ref
from kode_ebpx.engine.workbook import TemplateModel
from kode_ebpx.extensions import db
from kode_ebpx.models import BusinessPlan
from kode_ebpx.services import compute, kpis

from .test_app import _create_client


def test_shift_references():
    assert shift_rows_in_ref("F44:F51", "insert", 51) == "F44:F52"  # total étendu
    assert shift_rows_in_ref("F44:F51", "insert", 48) == "F44:F52"
    assert shift_rows_in_ref("F52", "insert", 51) == "F53"
    assert shift_rows_in_ref("$C$60", "insert", 51) == "$C$61"
    assert shift_rows_in_ref("D10:O10", "insert", 10) == "D10:O10"  # plage horizontale inchangée
    assert shift_rows_in_ref("F44:F52", "delete", 52) == "F44:F51"
    assert shift_rows_in_ref("F52", "delete", 52) is None
    assert shift_formula("=SUM(F4:F5)+'Autre feuille'!F6", "Dim", "Dim", "insert", 5) == "=SUM(F4:F6)+'Autre feuille'!F6"
    assert shift_formula("=Dim!F6*2", "Synthèse", "Dim", "insert", 5) == "=Dim!F7*2"


def _small_model():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Dim"
    ws.append(["Poste", "Qté", "Unité", "Prix", "Montant"])
    ws.append(["Chargeuse", 2, "u", 55, "=B2*D2"])
    ws.append(["Chariot", 1, "u", 18, "=B3*D3"])
    ws.append(["▸ Total", None, None, None, "=SUM(E2:E3)"])
    s = wb.create_sheet("Synthèse")
    s["A1"] = "Investissement"
    s["B1"] = "=Dim!E4"
    out = io.BytesIO()
    wb.save(out)
    return TemplateModel.from_xlsx(out.getvalue())


def test_insert_and_delete_row():
    m = _small_model()
    ops = [{"op": "insert", "id": "l1", "sheet": "Dim", "after": 3, "kind": "ligne", "texts": {"1": "Pont-bascule", "3": "u"}}]
    sheets, cells, added, refmap = apply_ops(m.sheets, m.cells, ops)
    m2 = TemplateModel(sheets, cells)
    assert added == {("Dim", 4): "l1"}
    assert m2.cells[("Dim", "E4")].formula == "=B4*D4"
    assert m2.cells[("Dim", "B4")].is_input and m2.cells[("Dim", "D4")].is_input
    assert m2.cells[("Dim", "E5")].formula == "=SUM(E2:E4)"
    assert m2.cells[("Synthèse", "B1")].formula == "=Dim!E5"
    assert refmap("Dim!E4") == "Dim!E5"
    v = m2.evaluate({("Dim", "B4"): 1, ("Dim", "D4"): 80})
    assert v[("Synthèse", "B1")] == 2 * 55 + 18 + 80
    # un « champ » : pas de formule, toutes les valeurs saisies
    s3, c3, _, _ = apply_ops(m.sheets, m.cells, [dict(ops[0], kind="champ")])
    assert TemplateModel(s3, c3).cells[("Dim", "E4")].formula is None
    # suppression : retour exact au modèle d'origine
    s4, c4, a4, _ = apply_ops(m.sheets, m.cells, ops + [{"op": "delete", "sheet": "Dim", "row": 4}])
    assert a4 == {} and {k: c.formula for k, c in c4.items()} == {k: c.formula for k, c in m.cells.items()}


def test_add_row_in_business_plan(admin):
    _create_client(admin)
    bp = BusinessPlan.query.one()
    _, values, _ = compute(bp)
    before = [k["value"] for k in kpis(bp, values)]
    admin.post(f"/bp/{bp.id}/feuille/Hypothèses", data={"c_C12": "9000"})
    page = admin.get(f"/bp/{bp.id}/feuille/Hypothèses").get_data(as_text=True)
    assert "js-add-row" in page and "Ajouter une ligne" in page
    r = admin.post(f"/bp/{bp.id}/lignes/Hypothèses",
                   data={"action": "ajouter", "after": 9, "kind": "champ", "label": "Taux de remise", "unit": "%",
                         "note": "Négocié avec les clients"})
    assert r.status_code == 302 and "nouvelle=10" in r.headers["Location"]
    db.session.refresh(bp)
    # la saisie de l'investissement suit sa ligne (C12 -> C13)
    assert bp.overrides() == {("Hypothèses", "C13"): 9000}
    model, values, _ = compute(bp)
    assert model.cells[("Hypothèses", "A10")].value == "Taux de remise"
    assert model.cells[("Hypothèses", "C10")].is_input
    page = admin.get(f"/bp/{bp.id}/feuille/Hypothèses").get_data(as_text=True)
    assert "Taux de remise" in page and "champ ajouté" in page and 'name="c_C10"' in page
    # saisie dans le nouveau champ
    admin.post(f"/bp/{bp.id}/feuille/Hypothèses", data={"c_C10": "3 %"})
    db.session.refresh(bp)
    assert bp.overrides()[("Hypothèses", "C10")] == 0.03
    # les indicateurs ne bougent pas : les formules des autres onglets ont suivi
    admin.post(f"/bp/{bp.id}/feuille/Hypothèses", data={"c_C13": "8000"})
    db.session.refresh(bp)
    _, values, _ = compute(bp)
    assert [k["value"] for k in kpis(bp, values)] == before
    # l'export contient la ligne
    wb = openpyxl.load_workbook(io.BytesIO(admin.get(f"/bp/{bp.id}/export").data))
    assert wb["Hypothèses"]["A10"].value == "Taux de remise"
    assert wb["Résultat"]["C10"].value == "=-Hypothèses!$C$13/Hypothèses!$C$14"
    # nouvelle version : la structure est reprise
    admin.post(f"/clients/{bp.client_id}/bp/nouveau", data={"name": "Scénario 2", "copy_from": bp.id})
    v2 = BusinessPlan.query.filter_by(name="Scénario 2").one()
    assert compute(v2)[0].cells[("Hypothèses", "A10")].value == "Taux de remise"
    # modification puis suppression
    op_id = bp.structure[0]["id"]
    admin.post(f"/bp/{bp.id}/lignes/Hypothèses", data={"action": "modifier", "id": op_id, "label": "Remise", "unit": "%"})
    db.session.refresh(bp)
    assert compute(bp)[0].cells[("Hypothèses", "A10")].value == "Remise"
    admin.post(f"/bp/{bp.id}/lignes/Hypothèses", data={"action": "supprimer", "id": op_id})
    db.session.refresh(bp)
    assert bp.structure == []
    assert bp.overrides() == {}  # 8000 = valeur du modèle
    _, values, _ = compute(bp)
    assert [k["value"] for k in kpis(bp, values)] == before


def test_add_row_rules(admin):
    _create_client(admin)
    bp = BusinessPlan.query.one()
    # pas après un titre ou un en-tête
    admin.post(f"/bp/{bp.id}/lignes/Hypothèses", data={"action": "ajouter", "after": 3, "label": "X"})
    db.session.refresh(bp)
    assert bp.structure == []
    bp.status = "valide"
    db.session.commit()
    admin.post(f"/bp/{bp.id}/lignes/Hypothèses", data={"action": "ajouter", "after": 4, "label": "X"})
    db.session.refresh(bp)
    assert bp.structure == []
