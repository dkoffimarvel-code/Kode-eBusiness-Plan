"""Domaines d'activité et modèles prédéfinis.

* « Traitement du caoutchouc naturel » : modèle issu d'un business plan réel
  du secteur. Le classeur n'est pas versionné dans le dépôt ; il est
  chargé depuis ``MODELES_DIR/caoutchouc_naturel.xlsx`` s'il est présent, ou
  importé plus tard depuis l'écran « Domaines d'activité ».
* « Modèle générique » : petit business plan construit par le code (sert de
  point de départ pour un nouveau domaine et pour les tests).
"""
from __future__ import annotations

import io

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

# Parité EUR/USD de l'onglet Hypothèses (euros pour 1 dollar) liée au taux de référence BCE
MARKET_LINK_EURUSD = {"ref": "Hypothèses!C10", "source": "BCE", "pair": "EUR/USD", "inverse": True,
                      "label": "Parité EUR/USD – taux de référence BCE"}

CAOUTCHOUC = {
    "code": "CAOUTCHOUC",
    "name": "Traitement du caoutchouc naturel",
    "description": (
        "Usinage du fond de tasse en caoutchouc technique spécifié (TSR10/TSR20) destiné à l'export FOB. "
        "Modèle : marché, dimensionnement, production, investissement, financement, charges, coût de revient, "
        "résultat, trésorerie annuelle et mensuelle, bilan et sensibilité sur six exercices."
    ),
    "file": "caoutchouc_naturel.xlsx",
    # Modèle de document rédigé, confidentiel lui aussi (non versionné)
    "document_file": "caoutchouc_naturel_document.txt",
    "template_name": "Business plan – unité de transformation de caoutchouc naturel",
    "currency_code": "XOF",
    "amount_unit": 1000,
    "config": {
        "unit_label": "KFCFA",
        "market_links": [MARKET_LINK_EURUSD],
        "kpis": [
            {"label": "Valeur actuelle nette (VAN)", "ref": "Trésorerie!C60", "kind": "money"},
            {"label": "TRI projet", "ref": "Trésorerie!C61", "kind": "pct"},
            {"label": "Indice de profitabilité", "ref": "Trésorerie!C62", "kind": "ratio"},
            {"label": "Délai de récupération actualisé (années)", "ref": "Trésorerie!C63", "kind": "number"},
            {"label": "Chiffre d'affaires – année 1", "ref": "Résultat!C13", "kind": "money"},
            {"label": "EBITDA – année 1", "ref": "Résultat!C21", "kind": "money"},
            {"label": "Résultat net – année 1", "ref": "Résultat!C29", "kind": "money"},
            {"label": "Besoin maximal de financement de campagne", "ref": "Trésorerie!C83", "kind": "money"},
        ],
        "chart": {
            "categories": "Résultat!C12:H12",
            "series": [
                {"label": "Chiffre d'affaires", "range": "Résultat!C13:H13"},
                {"label": "EBITDA", "range": "Résultat!C21:H21"},
                {"label": "Résultat net", "range": "Résultat!C29:H29"},
            ],
        },
        "text_cells": {
            "Lisez-moi!A1": "{{client.nom}} — PLAN D'AFFAIRES D'UNE UNITÉ DE TRANSFORMATION DE CAOUTCHOUC NATUREL TSR10",
        },
        "first_sheet": "Hypothèses",
    },
}

GENERIQUE = {
    "code": "GENERIQUE",
    "name": "Modèle générique",
    "description": "Business plan simplifié sur cinq ans (ventes, charges, investissement, financement, VAN/TRI).",
    "template_name": "Business plan générique 5 ans",
    "currency_code": "XOF",
    "amount_unit": 1000,
    "config": {
        "unit_label": "milliers",
        "kpis": [
            {"label": "Valeur actuelle nette (VAN)", "ref": "Trésorerie!C14", "kind": "money"},
            {"label": "TRI projet", "ref": "Trésorerie!C15", "kind": "pct"},
            {"label": "Chiffre d'affaires – année 1", "ref": "Résultat!C5", "kind": "money"},
            {"label": "Résultat net – année 1", "ref": "Résultat!C14", "kind": "money"},
        ],
        "chart": {
            "categories": "Résultat!C4:G4",
            "series": [
                {"label": "Chiffre d'affaires", "range": "Résultat!C5:G5"},
                {"label": "EBE", "range": "Résultat!C9:G9"},
                {"label": "Résultat net", "range": "Résultat!C14:G14"},
            ],
        },
        "first_sheet": "Hypothèses",
    },
}

BLUE = Font(color="FF0000FF")
BOLD = Font(bold=True)
TITLE = Font(bold=True, size=14)
HEAD_FILL = PatternFill("solid", fgColor="FF1F3864")
HEAD_FONT = Font(bold=True, color="FFFFFFFF")
KEY_FILL = PatternFill("solid", fgColor="FFF2E6D0")
YEARS = ["C", "D", "E", "F", "G"]


def _header(ws, row, first="An 0"):
    ws[f"A{row}"] = "Poste"
    ws[f"B{row}"] = first
    for i, col in enumerate(YEARS):
        ws[f"{col}{row}"] = f"An {i + 1}"
    for col in "ABCDEFG":
        ws[f"{col}{row}"].fill = HEAD_FILL
        ws[f"{col}{row}"].font = HEAD_FONT


def build_generic_workbook() -> bytes:
    """Construit le classeur du modèle générique (formules Excel natives)."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Lisez-moi"
    ws["A1"] = "{{client.nom}} — BUSINESS PLAN « {{bp.nom}} »"
    ws["A1"].font = TITLE
    ws["A3"] = "Modèle générique Kode eBPx. Montants en milliers de la devise du business plan."
    ws["A4"] = "Bleu = donnée d'entrée modifiable ; noir = formule."
    ws.column_dimensions["A"].width = 90

    h = wb.create_sheet("Hypothèses")
    h["A1"] = "HYPOTHÈSES"
    h["A1"].font = TITLE
    _header(h, 3, "Unité")
    rows = [
        # libellé, unité, an1, report (formule des années suivantes) ou liste
        ("Volume vendu", "unités", 10000, "growth"),
        ("Croissance annuelle des volumes", "%", 0.05, "same"),
        ("Prix de vente unitaire", "milliers", 1.2, "same"),
        ("Coût variable unitaire", "milliers", 0.7, "same"),
        ("Charges fixes annuelles", "milliers", 1500, "same"),
        ("Taux de l'impôt sur les bénéfices", "%", 0.25, "same"),
    ]
    r = 4
    for label, unit, v1, mode in rows:
        h[f"A{r}"] = label
        h[f"B{r}"] = unit
        h[f"C{r}"] = v1
        h[f"C{r}"].font = BLUE
        for i, col in enumerate(YEARS[1:], start=1):
            prev = YEARS[i - 1]
            if mode == "growth":
                h[f"{col}{r}"] = f"={prev}{r}*(1+{col}5)"
            else:
                h[f"{col}{r}"] = f"={prev}{r}"
            h[f"{col}{r}"].font = BLUE
        fmt = "0.0%" if unit == "%" else "#,##0.00" if v1 < 10 else "#,##0"
        for col in YEARS:
            h[f"{col}{r}"].number_format = fmt
        r += 1
    h["A11"] = "INVESTISSEMENT ET FINANCEMENT"
    h["A11"].font = BOLD
    single = [
        (12, "Investissement initial", "milliers", 8000, "#,##0"),
        (13, "Durée d'amortissement", "années", 5, "0"),
        (14, "Apport en fonds propres", "milliers", 3000, "#,##0"),
        (15, "Emprunt bancaire", "milliers", "=C12-C14", "#,##0"),
        (16, "Taux d'intérêt de l'emprunt", "%", 0.08, "0.0%"),
        (17, "Durée de l'emprunt", "années", 5, "0"),
        (18, "Taux d'actualisation", "%", 0.12, "0.0%"),
    ]
    for row, label, unit, v, fmt in single:
        h[f"A{row}"] = label
        h[f"B{row}"] = unit
        h[f"C{row}"] = v
        h[f"C{row}"].number_format = fmt
        if not (isinstance(v, str) and v.startswith("=")):
            h[f"C{row}"].font = BLUE
    h.column_dimensions["A"].width = 42

    res = wb.create_sheet("Résultat")
    res["A1"] = "COMPTE DE RÉSULTAT PRÉVISIONNEL"
    res["A1"].font = TITLE
    _header(res, 4, "")
    lines = [
        (5, "Chiffre d'affaires", "=Hypothèses!{c}4*Hypothèses!{c}6"),
        (6, "Coûts variables", "=-Hypothèses!{c}4*Hypothèses!{c}7"),
        (7, "Marge sur coûts variables", "={c}5+{c}6"),
        (8, "Charges fixes", "=-Hypothèses!{c}8"),
        (9, "EXCÉDENT BRUT D'EXPLOITATION", "={c}7+{c}8"),
        (10, "Dotations aux amortissements", "=-Hypothèses!$C$12/Hypothèses!$C$13"),
        (11, "Frais financiers", "=-Trésorerie!{p}20*Hypothèses!$C$16"),
        (12, "Résultat avant impôt", "={c}9+{c}10+{c}11"),
        (13, "Impôt sur les bénéfices", "=-MAX(0,{c}12)*Hypothèses!{c}9"),
        (14, "RÉSULTAT NET", "={c}12+{c}13"),
    ]
    prevs = ["B"] + YEARS[:-1]
    for row, label, f in lines:
        res[f"A{row}"] = label
        for col, p in zip(YEARS, prevs):
            res[f"{col}{row}"] = f.format(c=col, p=p)
            res[f"{col}{row}"].number_format = "#,##0;(#,##0);-"
        if label.isupper():
            for col in "ABCDEFG":
                res[f"{col}{row}"].font = BOLD
                res[f"{col}{row}"].fill = KEY_FILL
    res.column_dimensions["A"].width = 42

    t = wb.create_sheet("Trésorerie")
    t["A1"] = "FLUX DE TRÉSORERIE, VAN ET TRI"
    t["A1"].font = TITLE
    _header(t, 4)
    t["A5"] = "Résultat net"
    t["A6"] = "+ Dotations aux amortissements"
    t["A7"] = "Capacité d'autofinancement"
    t["A8"] = "− Investissements"
    t["A9"] = "+ Apports et emprunts"
    t["A10"] = "− Remboursement d'emprunt"
    t["A11"] = "FLUX NET DE TRÉSORERIE"
    t["A12"] = "Trésorerie cumulée"
    t["A13"] = "Flux du projet (CAF − investissements)"
    t["A14"] = "VALEUR ACTUELLE NETTE (VAN)"
    t["A15"] = "TAUX DE RENTABILITÉ INTERNE (TRI)"
    t["A19"] = "Emprunt – encours début de période"
    t["A20"] = "Emprunt – encours fin de période"
    t["B8"] = "=-Hypothèses!C12"
    t["B9"] = "=Hypothèses!C14+Hypothèses!C15"
    t["B11"] = "=SUM(B7:B10)"
    t["B12"] = "=B11"
    t["B13"] = "=B7+B8"
    t["B20"] = "=Hypothèses!C15"
    for col, p in zip(YEARS, prevs):
        t[f"{col}5"] = f"=Résultat!{col}14"
        t[f"{col}6"] = f"=-Résultat!{col}10"
        t[f"{col}7"] = f"={col}5+{col}6"
        t[f"{col}10"] = f"=-MIN({col}19,Hypothèses!$C$15/Hypothèses!$C$17)"
        t[f"{col}11"] = f"=SUM({col}7:{col}10)"
        t[f"{col}12"] = f"={p}12+{col}11"
        t[f"{col}13"] = f"={col}7+{col}8"
        t[f"{col}19"] = f"={p}20"
        t[f"{col}20"] = f"={col}19+{col}10"
    t["C14"] = "=B13+NPV(Hypothèses!C18,C13:G13)"
    t["C15"] = "=IFERROR(IRR(B13:G13),\"non calculable\")"
    for row in range(5, 21):
        for col in "BCDEFG":
            t[f"{col}{row}"].number_format = "#,##0;(#,##0);-"
    t["C15"].number_format = "0.0%"
    for row in (11, 14, 15):
        for col in "ABCDEFG":
            t[f"{col}{row}"].font = BOLD
    t.column_dimensions["A"].width = 42
    for wsx in (h, res, t):
        for col in "BCDEFG":
            wsx.column_dimensions[col].width = 13
        wsx.freeze_panes = "C5" if wsx is not h else "C4"
        for row in wsx.iter_rows(min_col=1, max_col=1):
            for c in row:
                c.alignment = Alignment(wrap_text=False)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


# ---------------------------------------------------------------------------
# Documents rédigés
# ---------------------------------------------------------------------------
# Document de départ d'un modèle qui n'en a pas : structure et exemples de syntaxe.
STARTER_DOCUMENT = """---
surtitre: {{client.nom}}
titre: Plan d'affaires — {{bp.nom}}
sous-titre: {{domaine}}
lieu: {{client.ville}} {{client.pays}} · {{date}}
mention: Montants en {{devise}}.
pied: {{client.nom}} — Plan d'affaires
filigrane: auto
---

[[sommaire]]

[[saut de page]]

# 1. Synthèse

Rédigez ici la synthèse du projet. Le bouton « Aide à la rédaction » rappelle comment insérer les valeurs, tableaux et graphiques du modèle.

# 2. Le projet

# 3. Le marché

# 4. Prévisions financières

# 5. Rentabilité
"""

GENERIC_DOCUMENT = """---
surtitre: {{client.nom}}
titre: Plan d'affaires — {{bp.nom}}
sous-titre: Business plan sur cinq ans
lieu: {{client.ville}} {{client.pays}} · {{date}}
mention: Montants en milliers de {{devise}}.
pied: {{client.nom}} — Plan d'affaires {{bp.nom}}
filigrane: auto
---

[[sommaire]]

[[saut de page]]

[[scénario prix-10
Hypothèses!C6:G6 = 1,08
]]

[[scénario volume-20
Hypothèses!C4 = 8000
]]

# 1. Synthèse

{{client.nom}} prévoit un chiffre d'affaires de {{=Résultat!C5}} en année 1 et de {{=Résultat!G5}} en année 5, pour un investissement initial de {{=Hypothèses!C12}}.

[[indicateurs
Chiffre d'affaires (an 1) | {{=Résultat!C5}} | {{=Hypothèses!C4}} unités vendues
Excédent brut d'exploitation (an 1) | {{=Résultat!C9}} | avant amortissements et frais financiers
Résultat net (an 1) | {{=Résultat!C14}} | après impôt
Investissement initial | {{=Hypothèses!C12}} | dont {{=Hypothèses!C14}} de fonds propres
VAN | {{=Trésorerie!C14}} | au taux de {{=Hypothèses!C18 %}}
TRI du projet | {{=Trésorerie!C15 0,0%}} | sur cinq ans
]]

::: encadré Points clés
- Croissance annuelle des volumes de {{=Hypothèses!C5 %}}.
- Emprunt bancaire de {{=Hypothèses!C15}} sur {{=Hypothèses!C17}} ans au taux de {{=Hypothèses!C16 0,0%}}.
:::

# 2. Le projet

Décrivez ici le projet, le produit et son marché.

# 3. Prévisions financières

## 3.1 Compte de résultat

[[tableau
colonnes: | An 1 | An 2 | An 3 | An 4 | An 5
ligne: Chiffre d'affaires | Résultat!C5:G5
ligne: Coûts variables | Résultat!C6:G6
gras: Marge sur coûts variables | Résultat!C7:G7
ligne: Charges fixes | Résultat!C8:G8
total: Excédent brut d'exploitation | Résultat!C9:G9
ligne: Dotations aux amortissements | Résultat!C10:G10
ligne: Frais financiers | Résultat!C11:G11
ligne: Impôt sur les bénéfices | Résultat!C13:G13
total: Résultat net | Résultat!C14:G14
]]

[[graphique
type: barres
catégories: An 1 | An 2 | An 3 | An 4 | An 5
série: Chiffre d'affaires | Résultat!C5:G5
série: Résultat net | Résultat!C14:G14
étiquettes: toutes
légende: Figure 1 — Chiffre d'affaires et résultat net prévisionnels.
]]

## 3.2 Flux de trésorerie

[[tableau
colonnes: | An 0 | An 1 | An 2 | An 3 | An 4 | An 5
ligne: Capacité d'autofinancement | Trésorerie!B7:G7
ligne: Investissements | Trésorerie!B8:G8
ligne: Apports et emprunts | Trésorerie!B9:G9
ligne: Remboursement d'emprunt | Trésorerie!B10:G10
total: Flux net de trésorerie | Trésorerie!B11:G11
ligne: Trésorerie cumulée | Trésorerie!B12:G12
]]

# 4. Rentabilité et sensibilité

[[tableau
colonnes: Scénario | VAN | TRI
ligne: Base | {{=Trésorerie!C14}} | {{=Trésorerie!C15 0,0%}}
ligne: Prix de vente −10 % | {{=Trésorerie!C14@prix-10}} | {{=Trésorerie!C15@prix-10 0,0%}}
ligne: Volume de départ −20 % | {{=Trésorerie!C14@volume-20}} | {{=Trésorerie!C15@volume-20 0,0%}}
note: Chaque scénario est recalculé avec le modèle complet du business plan.
]]
"""
