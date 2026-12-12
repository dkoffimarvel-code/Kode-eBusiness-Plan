import io

import openpyxl

from kode_ebpx.extensions import db
from kode_ebpx.models import BusinessPlan, Client, Company, Domain, Role, User

from .conftest import CAOUTCHOUC, login


def _generic():
    return Domain.query.filter_by(code="GENERIQUE").one()


def _create_client(c, name="Usine Test", bp_name="BP initial", domain=None):
    domain = domain or _generic()
    return c.post("/clients/nouveau", data={"name": name, "domain_id": domain.id, "bp_name": bp_name,
                                            "city": "Abidjan"}, follow_redirects=True)


def test_admin_login_and_dashboard(admin):
    r = admin.get("/")
    assert "Tableau de bord" in r.get_data(as_text=True)


def test_bad_password(client):
    r = login(client, password="x")
    assert "incorrect" in r.get_data(as_text=True)


def test_client_creation_generates_business_plan(admin):
    r = _create_client(admin)
    assert r.status_code == 200
    cl = Client.query.filter_by(name="Usine Test").one()
    assert len(cl.business_plans) == 1
    bp = cl.business_plans[0]
    assert bp.name == "BP initial" and bp.template.domain.code == "GENERIQUE"
    assert "Valeur actuelle nette" in r.get_data(as_text=True)


def test_edit_inputs_recalculates_and_versions(admin):
    _create_client(admin)
    bp = BusinessPlan.query.one()
    r = admin.get(f"/bp/{bp.id}/feuille/Hypothèses")
    assert 'name="c_C6"' in r.get_data(as_text=True)
    admin.post(f"/bp/{bp.id}/feuille/Hypothèses", data={"c_C6": "1,5", "c_E4": "20 000"})
    db.session.refresh(bp)
    ov = bp.overrides()
    assert ov[("Hypothèses", "C6")] == 1.5 and ov[("Hypothèses", "E4")] == 20000
    from kode_ebpx.services import compute
    _, values, _ = compute(bp)
    assert values[("Résultat", "C5")] == 15000
    # retour à la formule en vidant la cellule
    admin.post(f"/bp/{bp.id}/feuille/Hypothèses", data={"c_E4": ""})
    db.session.refresh(bp)
    assert ("Hypothèses", "E4") not in bp.overrides()
    # nouvelle version par copie
    admin.post(f"/clients/{bp.client_id}/bp/nouveau", data={"name": bp.name, "copy_from": bp.id})
    v2 = BusinessPlan.query.filter_by(version=2).one()
    assert v2.overrides()[("Hypothèses", "C6")] == 1.5 and v2.parent_id == bp.id


def test_locked_bp_cannot_be_edited(admin):
    _create_client(admin)
    bp = BusinessPlan.query.one()
    admin.post(f"/bp/{bp.id}/statut", data={"status": "valide"})
    r = admin.post(f"/bp/{bp.id}/feuille/Hypothèses", data={"c_C6": "3"}, follow_redirects=True)
    assert "validé ou archivé" in r.get_data(as_text=True)


def test_export_excel(admin):
    _create_client(admin)
    bp = BusinessPlan.query.one()
    admin.post(f"/bp/{bp.id}/feuille/Hypothèses", data={"c_C6": "2"})
    for mode in ("formules", "valeurs"):
        r = admin.get(f"/bp/{bp.id}/export?mode={mode}&devise=EUR")
        assert r.status_code == 200
        wb = openpyxl.load_workbook(io.BytesIO(r.data))
        assert wb.sheetnames[0] == "Page de garde"
        assert wb["Hypothèses"]["C6"].value == 2
        assert "Usine Test" in wb["Lisez-moi"]["A1"].value
        if mode == "valeurs":
            assert wb["Résultat"]["C5"].value == 20000
        else:
            assert wb["Résultat"]["C5"].value.startswith("=")


def test_multi_company_isolation_and_rights(admin, app):
    _create_client(admin)
    bp = BusinessPlan.query.one()
    # nouvelle société + utilisateur lecteur limité à cette société
    admin.post("/societes/nouvelle", data={"code": "S2", "name": "Société 2", "base_currency_id": 3})
    s2 = Company.query.filter_by(code="S2").one()
    lecteur = Role.query.filter_by(name="Lecteur").one()
    admin.post("/utilisateurs/nouveau", data={"username": "jean", "password": "secret12",
                                              f"role_{s2.id}": lecteur.id})
    u = User.query.filter_by(username="jean").one()
    assert u.permissions_for(s2.id) == {"clients.view", "bp.view"}
    admin.get("/deconnexion")
    login(admin, "jean", "secret12")
    assert admin.get(f"/bp/{bp.id}").status_code == 404  # autre société
    assert admin.get("/clients/nouveau").status_code == 403  # lecteur
    assert admin.get("/clients").status_code == 200
    assert admin.get("/utilisateurs").status_code == 403


def test_fine_grained_permissions(admin):
    analyste = Role.query.filter_by(name="Analyste financier").one()
    kode = Company.query.filter_by(code="KODE").one()
    admin.post("/utilisateurs/nouveau", data={"username": "awa", "password": "secret12",
                                              f"role_{kode.id}": analyste.id, f"deny_{kode.id}": "bp.export",
                                              f"extra_{kode.id}": "bp.validate"})
    u = User.query.filter_by(username="awa").one()
    perms = u.permissions_for(kode.id)
    assert "bp.export" not in perms and "bp.validate" in perms and "bp.edit" in perms


def test_admin_credentials_are_editable(admin):
    admin.post("/profil", data={"current_password": "admin1234", "username": "superviseur",
                                "new_password": "nouveau99", "new_password2": "nouveau99"})
    admin.get("/deconnexion")
    assert "Tableau de bord" in login(admin, "superviseur", "nouveau99").get_data(as_text=True)


def test_new_domain_and_template_upload(admin):
    admin.post("/domaines/nouveau", data={"code": "CACAO", "name": "Transformation du cacao", "init_generic": "on"})
    d = Domain.query.filter_by(code="CACAO").one()
    assert d.active_template is not None
    from kode_ebpx.presets import build_generic_workbook
    r = admin.post(f"/domaines/{d.id}/modeles", data={"file": (io.BytesIO(build_generic_workbook()), "cacao.xlsx"),
                                                     "activate": "on", "name": "Cacao v2"},
                   content_type="multipart/form-data", follow_redirects=True)
    assert "Modèle v2 importé" in r.get_data(as_text=True)
    db.session.refresh(d)
    assert d.active_template.version == 2
    r = _create_client(admin, "Cacao SA", "BP cacao", d)
    assert Client.query.filter_by(name="Cacao SA").one().business_plans[0].template.version == 2


def test_exchange_rates(admin):
    kode = Company.query.filter_by(code="KODE").one()
    assert round(kode.rate("EUR", "XOF"), 3) == 655.957
    assert round(kode.rate("XOF", "EUR") * 655.957, 6) == 1
    assert kode.rate("EUR", "USD") is not None  # via la devise de base


def test_caoutchouc_domain(admin):
    d = Domain.query.filter_by(code="CAOUTCHOUC").one()
    if not CAOUTCHOUC.is_file():
        assert d.active_template is None
        return
    r = _create_client(admin, "Usine Caoutchouc SA", "BP usine 5 T/h", d)
    assert r.status_code == 200
    bp = Client.query.filter_by(name="Usine Caoutchouc SA").one().business_plans[0]
    page = admin.get(f"/bp/{bp.id}").get_data(as_text=True)
    from kode_ebpx.engine.workbook import format_value
    van_excel = openpyxl.load_workbook(CAOUTCHOUC, data_only=True)["Trésorerie"]["C60"].value
    assert format_value(van_excel, "#,##0") in page  # VAN identique à celle calculée par Excel
    assert admin.get(f"/bp/{bp.id}/feuille/Dimensionnement").status_code == 200
    r = admin.get(f"/bp/{bp.id}/export")
    wb = openpyxl.load_workbook(io.BytesIO(r.data))
    assert len(wb.sheetnames) == 15


def test_delete_business_plan(admin):
    _create_client(admin)
    bp = BusinessPlan.query.one()
    admin.post(f"/bp/{bp.id}/feuille/Hypothèses", data={"c_C6": "2"})
    admin.post(f"/clients/{bp.client_id}/bp/nouveau", data={"name": "Scénario 2", "copy_from": bp.id})
    v2 = BusinessPlan.query.filter_by(name="Scénario 2").one()
    page = admin.get(f"/clients/{bp.client_id}").get_data(as_text=True)
    assert f'action="/bp/{bp.id}/supprimer"' in page
    r = admin.post(f"/bp/{bp.id}/supprimer", data={"next": "/business-plans"})
    assert r.status_code == 302 and r.headers["Location"].endswith("/business-plans")
    assert db.session.get(BusinessPlan, bp.id) is None
    db.session.refresh(v2)
    assert v2.parent_id is None and v2.overrides()[("Hypothèses", "C6")] == 2


def test_delete_requires_permission(admin):
    _create_client(admin)
    bp = BusinessPlan.query.one()
    analyste = Role.query.filter_by(name="Analyste financier").one()
    kode = Company.query.filter_by(code="KODE").one()
    admin.post("/utilisateurs/nouveau", data={"username": "ana", "password": "secret12", f"role_{kode.id}": analyste.id})
    admin.get("/deconnexion")
    login(admin, "ana", "secret12")
    assert "/supprimer" not in admin.get(f"/bp/{bp.id}").get_data(as_text=True)
    assert admin.post(f"/bp/{bp.id}/supprimer").status_code == 403


def test_native_sheet_screen(admin):
    _create_client(admin)
    bp = BusinessPlan.query.one()
    page = admin.get(f"/bp/{bp.id}/feuille/Hypothèses").get_data(as_text=True)
    assert "native-block" in page and "INVESTISSEMENT ET FINANCEMENT" in page
    assert 'name="c_C6"' in page and "Vue tableur" in page
    # la vue tableur reste disponible
    assert "table class=\"sheet\"" in admin.get(f"/bp/{bp.id}/feuille/Hypothèses?vue=grille").get_data(as_text=True)
    # le modèle est stocké en base : onglets, lignes et cellules
    from kode_ebpx.models import TemplateCell, TemplateSheet
    assert TemplateSheet.query.filter_by(template_id=bp.template_id).count() == 4
    assert TemplateCell.query.join(TemplateSheet).filter(TemplateSheet.template_id == bp.template_id).count() > 50


def test_template_editor_changes_model(admin):
    from kode_ebpx.services import compute
    _create_client(admin)
    bp = BusinessPlan.query.one()
    t = bp.template
    rev = t.revision
    # nouveau prix par défaut + nouvelle ligne avec formule
    r = admin.post(f"/modeles/{t.id}/onglets/Hypothèses",
                   data={"v_C6": "2", "new_addr": "A20", "new_value": "Prix majoré"}, follow_redirects=True)
    assert "modification" in r.get_data(as_text=True)
    admin.post(f"/modeles/{t.id}/onglets/Hypothèses", data={"new_addr": "C20", "new_value": "=C6*1,1".replace(",", "."),
                                                          "new_input": "on"})
    db.session.refresh(t)
    assert t.revision > rev
    _, values, _ = compute(bp)
    assert values[("Résultat", "C5")] == 20000
    assert abs(values[("Hypothèses", "C20")] - 2.2) < 1e-9
    # formule invalide refusée
    r = admin.post(f"/modeles/{t.id}/onglets/Hypothèses", data={"v_C7": "=SUM(("}, follow_redirects=True)
    assert "Formule invalide" in r.get_data(as_text=True)
    # le type de ligne est modifiable
    admin.post(f"/modeles/{t.id}/onglets/Hypothèses", data={"role_4": "total"})
    from kode_ebpx.models import TemplateSheet
    assert TemplateSheet.query.filter_by(template_id=t.id, name="Hypothèses").one().roles[4] == "total"


def test_duplicate_template_version(admin):
    d = Domain.query.filter_by(code="GENERIQUE").one()
    t = d.active_template
    admin.post(f"/modeles/{t.id}/dupliquer")
    db.session.refresh(d)
    assert len(d.templates) == 2 and d.active_template.id == t.id
    nt = [x for x in d.templates if x.id != t.id][0]
    from kode_ebpx.services import template_model
    assert len(template_model(nt).cells) == len(template_model(t).cells)
