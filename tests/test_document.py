"""Document rédigé du business plan : langage, valeurs liées, scénarios, exports PDF et Word."""
import io
import zipfile

import pytest

from kode_ebpx import document
from kode_ebpx.document import markup
from kode_ebpx.document.pdf import find_browser
from kode_ebpx.document.resolve import Resolver, fmt_number
from kode_ebpx.extensions import db
from kode_ebpx.models import BusinessPlan, BPValue
from kode_ebpx.services import compute, document_text

from .test_app import _create_client


def S(x: str) -> str:
    """Espaces insécables (milliers, « % ») ramenées à des espaces ordinaires pour les comparaisons."""
    return x.replace("\xa0", " ")

VALUES = {("R", "C13"): 41537558.27, ("R", "D13"): 44133655.66, ("R", "C22"): 0.1075, ("R", "D22"): 0.1098,
          ("R", "C14"): -30122810.0, ("R", "D14"): None, ("T", "C61"): 0.3827, ("I", "B7"): 410000.0,
          ("I", "B21"): 6542810.4, ("H", "C10"): 0.9248, ("H", "C5"): 2, ("H", "C6"): 3}

SAMPLE = """---
titre: Plan d'affaires de {{client.nom}}
pied: {{client.nom}} — plan d'affaires
---

[[sommaire]]

[[scénario haut
H!C5 = 4
]]

# 1. Synthèse

Le chiffre d'affaires atteint **{{=R!C13 ÷1000}} M** et le TRI {{=R!C99 0,0%}}{{=T!C61 0,0%}}.

[[indicateurs
CA (an 1) | {{=R!C13 ÷1000}} M | marge {{=R!C22 0,0%}}
]]

::: encadré Conditions
1. Premier point.
2. Second point
   sur deux lignes.
:::

# 2. Chiffres

[[tableau
colonnes: M | An 1 | An 2
échelle: 1000
ligne: Chiffre d'affaires | R!C13:D13
ligne: Coût | R!C14:D14
ligne: Marge | R!C22:D22 | format=0,0%
total: Terrain | I!B7 | I!B7 / I!B21 0,0%
]]

[[graphique
type: barres
catégories: An 1 | An 2
série: CA | R!C13:D13
échelle: 1000
légende: Figure 1 — CA.
]]

::: forces Interne
- Atout
:::

::: menaces Externe
- Risque
:::
"""


def test_french_number_format():
    assert S(fmt_number(41537558.27, "0", 1000)) == "41 538"
    assert S(fmt_number(-30122.8)) == "−30 123"
    assert S(fmt_number(0.3827, "0,0%")) == "38,3 %"
    assert fmt_number(-0.2, "0") == "0"  # pas de « −0 »
    assert fmt_number(2.3, "0,00") == "2,30"


def test_parse_blocks():
    d = markup.parse(SAMPLE)
    assert d.meta["titre"].startswith("Plan d'affaires")
    kinds = [b.kind for b in d.blocks]
    assert kinds[:4] == ["toc", "scenario", "h1", "p"]
    assert "table" in kinds and "chart" in kinds and "kpis" in kinds
    box = next(b for b in d.blocks if b.kind == "box")
    assert box.text == "Conditions" and box.children[0].items[1] == "Second point sur deux lignes."
    assert d.headings() == ["1. Synthèse", "2. Chiffres"]
    pre, sections = markup.split_sections(SAMPLE)
    assert [t for t, _ in sections] == ["1. Synthèse", "2. Chiffres"]
    assert markup.parse(markup.join_sections(pre, sections)).headings() == d.headings()


def test_resolver_values_tables_and_scenarios():
    seen = []

    def evaluate(extra):
        seen.append(extra)
        return {**VALUES, ("H", "C6"): VALUES[("H", "C6")] * extra[("H", "C5")]}

    doc, r = document.build(SAMPLE, VALUES, {"client.nom": "ACME"}, evaluate)
    assert S(r.text("{{=R!C13 ÷1000}} / {{=H!C10 inv 0,0000}} / {{client.nom}}")) == "41 538 / 1,0813 / ACME"
    assert r.text("{{=H!C6@haut}}") == "12" and seen == [{("H", "C5"): 4.0}]
    t = r.table(next(b for b in doc.blocks if b.kind == "table"))
    cells = [[S("".join(x[0] for x in c["runs"])) for c in row["cells"]] for row in t["rows"]]
    assert cells[0] == ["Chiffre d'affaires", "41 538", "44 134"]
    assert cells[1] == ["Coût", "−30 123", "0"]  # cellule vide d'une plage numérique : 0
    assert cells[2] == ["Marge", "10,8 %", "11,0 %"]  # un pourcentage n'est pas mis à l'échelle
    assert cells[3] == ["Terrain", "410", "6,3 %"]  # calcul et format propres à la cellule
    assert t["numeric"] == {1, 2}
    r.text("{{=Inconnu!A1}}")
    assert any("Inconnu" in e for e in r.errors)
    assert r.series("H!C5 + H!C6 × H!C5") == [8]


def test_html_rendering():
    html = S(document.to_html(SAMPLE, VALUES, {"client.nom": "ACME"}, evaluate=lambda e: VALUES))
    assert "Plan d&#39;affaires de ACME" in html
    assert '<div class="toc">' in html and "1. Synthèse" in html
    assert "<strong>41 538 M</strong>" in html and "38,3 %" in html
    assert '<div class="swot">' in html and "FORCES" in html and "MENACES" in html
    assert "<svg" in html and "Figure 1 — CA." in html
    assert html.count('<div class="kpi">') == 1


def test_docx_rendering():
    data = document.to_docx(SAMPLE, VALUES, {"client.nom": "ACME"}, evaluate=lambda e: VALUES)
    z = zipfile.ZipFile(io.BytesIO(data))
    xml = S(z.read("word/document.xml").decode())
    assert "Plan d'affaires de ACME" in xml and "41 538" in xml and "38,3 %" in xml
    assert any(n.startswith("word/media/") for n in z.namelist())  # graphique
    footer = "".join(z.read(n).decode() for n in z.namelist() if n.startswith("word/footer"))
    assert "NUMPAGES" in footer and "ACME — plan d'affaires" in footer


@pytest.mark.skipif(not find_browser(), reason="aucun navigateur Chrome/Edge/Chromium pour l'export PDF")
def test_pdf_rendering():
    from pypdf import PdfReader

    data = document.to_pdf(SAMPLE, VALUES, {"client.nom": "ACME"}, status="brouillon", evaluate=lambda e: VALUES)
    reader = PdfReader(io.BytesIO(data))
    text = S("".join(p.extract_text() for p in reader.pages))
    assert "41 538" in text and "page 1 / " in text and "DRAFT" in text
    validated = document.to_pdf(SAMPLE, VALUES, {"client.nom": "ACME"}, status="valide", evaluate=lambda e: VALUES)
    assert "DRAFT" not in "".join(p.extract_text() for p in PdfReader(io.BytesIO(validated)).pages)


def test_business_plan_document_screens(admin):
    _create_client(admin)
    b = BusinessPlan.query.one()
    assert b.template.document_md and "Trésorerie!C14" in document_text(b)
    r = admin.get(f"/bp/{b.id}/document")
    assert r.status_code == 200 and "Rédiger" in r.get_data(as_text=True)
    html = S(admin.get(f"/bp/{b.id}/document/apercu").get_data(as_text=True))
    _, values, _ = compute(b)
    van = S(fmt_number(values[("Trésorerie", "C14")], "0"))
    assert van in html and "Usine Test" in html

    # les tableaux suivent les données du business plan
    db.session.add(BPValue(bp=b, sheet="Hypothèses", cell="C4", num_value=20000))
    db.session.commit()
    _, values2, _ = compute(b)
    html2 = S(admin.get(f"/bp/{b.id}/document/apercu").get_data(as_text=True))
    assert S(fmt_number(values2[("Résultat", "C5")], "0")) in html2 and values2 != values

    # rédaction d'un chapitre
    r = admin.get(f"/bp/{b.id}/document/rediger?partie=1")
    assert r.status_code == 200 and "2. Le projet" in r.get_data(as_text=True)
    r = admin.post(f"/bp/{b.id}/document/rediger", data={
        "partie": "1", "titre": "2. Le projet", "contenu": "Une usine moderne de {{=Hypothèses!C4}} unités.",
        "action": "enregistrer"}, follow_redirects=True)
    assert "Document enregistré" in r.get_data(as_text=True)
    db.session.refresh(b)
    assert "Une usine moderne" in b.document_md and "# 1. Synthèse" in b.document_md
    assert "20 000 unités" in S(admin.get(f"/bp/{b.id}/document/apercu").get_data(as_text=True))

    # référence erronée signalée
    r = admin.post(f"/bp/{b.id}/document/rediger", data={
        "partie": "1", "titre": "2. Le projet", "contenu": "{{=Inexistant!A1}}", "action": "enregistrer"},
        follow_redirects=True)
    assert "Onglet inconnu : Inexistant" in r.get_data(as_text=True)

    # ajout d'un chapitre
    admin.post(f"/bp/{b.id}/document/rediger", data={"partie": "1", "titre": "2. Le projet", "contenu": "x",
                                                    "action": "ajouter", "nouveau_titre": "2 bis. Équipe"})
    db.session.refresh(b)
    titles = markup.parse(b.document_md).headings()
    assert titles[1:3] == ["2. Le projet", "2 bis. Équipe"]

    # export Word
    r = admin.get(f"/bp/{b.id}/document/word")
    assert r.status_code == 200 and r.data[:2] == b"PK"
    assert "attachment" in r.headers["Content-Disposition"] and ".docx" in r.headers["Content-Disposition"]

    # nouvelle version : le document est repris
    admin.post(f"/clients/{b.client_id}/bp/nouveau", data={"name": b.name, "copy_from": b.id})
    v2 = BusinessPlan.query.filter_by(version=2).one()
    assert v2.document_md == b.document_md

    # retour au modèle
    admin.post(f"/bp/{b.id}/document/rediger", data={"action": "reinitialiser"})
    db.session.refresh(b)
    assert b.document_md is None


@pytest.mark.skipif(not find_browser(), reason="aucun navigateur Chrome/Edge/Chromium pour l'export PDF")
def test_business_plan_pdf_export(admin):
    _create_client(admin)
    b = BusinessPlan.query.one()
    r = admin.get(f"/bp/{b.id}/document/pdf")
    assert r.status_code == 200 and r.data[:5] == b"%PDF-"


def test_template_document_editor(admin):
    _create_client(admin)
    t = BusinessPlan.query.one().template
    r = admin.get(f"/modeles/{t.id}/document")
    assert r.status_code == 200 and "Document rédigé du modèle" in r.get_data(as_text=True)
    admin.post(f"/modeles/{t.id}/document", data={"contenu": "# Seul chapitre\n\nCA : {{=Résultat!C5}}"})
    db.session.refresh(t)
    assert t.document_md.startswith("# Seul chapitre")
    html = S(admin.get(f"/modeles/{t.id}/document/apercu").get_data(as_text=True))
    assert "Seul chapitre" in html and "CA : 12" in html
