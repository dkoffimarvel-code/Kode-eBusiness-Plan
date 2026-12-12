"""Règles métier : création de clients et de business plans, calcul, export."""
from __future__ import annotations

import io
import json
import re
from datetime import date, datetime

import openpyxl
from flask import g
from flask_login import current_user
from openpyxl.styles import Alignment, Font, PatternFill

from .engine.formula import XLError, expand_range, split_ref
from .engine.structure import apply_ops
from .engine.workbook import (CellInfo, SheetInfo, TemplateModel, fill_placeholders, format_value, load_model,
                              parse_xlsx)
from .extensions import db
from .models import (AuditLog, BPTemplate, BPValue, BusinessPlan, Client, Company, Currency, Domain, TemplateCell,
                     TemplateSheet, utcnow)


class BusinessError(Exception):
    """Erreur fonctionnelle affichée à l'utilisateur."""


# ---------------------------------------------------------------------------
# Journal
# ---------------------------------------------------------------------------
def audit(action: str, obj=None, details: str | dict | None = None, company_id=None):
    if isinstance(details, dict):
        details = json.dumps(details, ensure_ascii=False, default=str)
    user_id = current_user.id if current_user and getattr(current_user, "is_authenticated", False) else None
    if company_id is None:
        company_id = getattr(getattr(g, "company", None), "id", None)
    db.session.add(
        AuditLog(
            user_id=user_id,
            company_id=company_id,
            action=action,
            object_type=type(obj).__name__ if obj is not None else None,
            object_id=getattr(obj, "id", None),
            details=details,
        )
    )


# ---------------------------------------------------------------------------
# Modèles
# ---------------------------------------------------------------------------
def template_model(template: BPTemplate) -> TemplateModel:
    """Modèle de calcul construit à partir de la définition stockée en base."""
    return load_model(template.cache_key, lambda: load_definition(template))


def bp_model(bp: BusinessPlan) -> TemplateModel:
    """Modèle de calcul d'un business plan : celui du modèle, complété des lignes ajoutées."""
    base = template_model(bp.template)
    ops = bp.structure
    if not ops:
        return base
    tpl = bp.template
    return load_model((tpl.cache_key, "bp", bp.structure_json, tpl.config_json),
                      lambda: _build_structured(base, ops, tpl.config))


def _build_structured(base: TemplateModel, ops: list, config: dict) -> TemplateModel:
    notes = {op.get("sheet"): _notes_cols(base, op.get("sheet")) for op in ops if base.sheet(op.get("sheet"))}
    sheets, cells, added, refmap = apply_ops(base.sheets, base.cells, ops, notes_cols=notes)
    model = TemplateModel(sheets, cells)
    model.added_rows = added
    model.bp_config = _shift_config(config, refmap)
    # les colonnes de commentaires restent celles du modèle
    model.__dict__["_notes_cache"] = dict(notes)
    return model


def _shift_config(config: dict, refmap) -> dict:
    cfg = json.loads(json.dumps(config or {}))
    for k in cfg.get("kpis", []):
        if k.get("ref"):
            k["ref"] = refmap(k["ref"])
    ch = cfg.get("chart")
    if ch:
        if ch.get("categories"):
            ch["categories"] = refmap(ch["categories"])
        for se in ch.get("series", []):
            if se.get("range"):
                se["range"] = refmap(se["range"])
    for link in cfg.get("market_links", []) or []:
        if link.get("ref"):
            link["ref"] = refmap(link["ref"])
    if cfg.get("text_cells"):
        cfg["text_cells"] = {refmap(k): v for k, v in cfg["text_cells"].items()}
    return cfg


def bp_config(bp: BusinessPlan) -> dict:
    """Paramétrage du modèle (indicateurs, graphique), références ajustées aux lignes ajoutées."""
    if not bp.structure:
        return bp.template.config
    return getattr(bp_model(bp), "bp_config", None) or bp.template.config


def validate_template_file(data: bytes):
    try:
        sheets, cells = parse_xlsx(data)
    except Exception as e:  # fichier illisible
        raise BusinessError(f"Le fichier n'est pas un classeur Excel valide ({e}).") from e
    if not sheets:
        raise BusinessError("Le classeur ne contient aucune feuille.")
    return sheets, cells


def _style(c: CellInfo) -> str:
    st = {k: getattr(c, k) for k in ("bold", "italic", "font_color", "fill", "align", "indent", "wrap") if getattr(c, k)}
    return json.dumps(st, separators=(",", ":"))


def store_definition(template: BPTemplate, sheets, cells):
    """Enregistre en base les onglets, lignes et cellules d'un modèle."""
    db.session.flush()
    for old in list(template.sheets):
        db.session.delete(old)
    db.session.flush()
    by_sheet = {}
    for pos, info in enumerate(sheets):
        ts = TemplateSheet(
            template=template, position=pos, name=info.name, kind=info.kind, max_row=info.max_row,
            max_col=info.max_col,
            layout_json=json.dumps({"col_widths": info.col_widths, "merged": info.merged,
                                    "hidden_cols": sorted(info.hidden_cols), "hidden_rows": sorted(info.hidden_rows),
                                    "freeze": info.freeze}),
        )
        ts.roles = info.roles
        db.session.add(ts)
        by_sheet[info.name] = ts
    db.session.flush()
    rows = []
    for (sheet, addr), c in cells.items():
        v = c.value
        rows.append({
            "sheet_id": by_sheet[sheet].id, "addr": addr, "row": c.row, "col": c.col,
            "num_value": float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None,
            "text_value": v if isinstance(v, str) else (("VRAI" if v else "FAUX") if isinstance(v, bool) else None),
            "formula": c.formula, "number_format": c.number_format or "General", "is_input": bool(c.is_input),
            "critical": bool(c.critical), "style_json": _style(c),
        })
    for i in range(0, len(rows), 1000):
        db.session.execute(db.insert(TemplateCell), rows[i:i + 1000])
    template.revision = (template.revision or 0) + 1


def load_definition(template: BPTemplate) -> TemplateModel:
    if not template.sheets:  # modèle importé avant le stockage en base
        sheets, cells = parse_xlsx(template.file_data)
        store_definition(template, sheets, cells)
        db.session.commit()
    sheets, cells = [], {}
    ids = {}
    for ts in template.sheets:
        lay = ts.layout
        info = SheetInfo(ts.name, ts.max_row, ts.max_col, col_widths=lay.get("col_widths", {}),
                         merged=[tuple(m) for m in lay.get("merged", [])], hidden_cols=set(lay.get("hidden_cols", [])),
                         hidden_rows=set(lay.get("hidden_rows", [])), freeze=lay.get("freeze"), roles=ts.roles,
                         kind=ts.kind)
        sheets.append(info)
        ids[ts.id] = ts.name
    q = db.session.execute(
        db.select(TemplateCell.sheet_id, TemplateCell.addr, TemplateCell.row, TemplateCell.col, TemplateCell.num_value,
                  TemplateCell.text_value, TemplateCell.formula, TemplateCell.number_format, TemplateCell.is_input,
                  TemplateCell.critical, TemplateCell.style_json).where(TemplateCell.sheet_id.in_(list(ids)))
    )
    for sid, addr, row, col, num, text, formula, fmt, is_input, critical, style in q:
        name = ids[sid]
        v = num if num is not None else text
        if isinstance(v, float) and v.is_integer() and abs(v) < 1e15:
            v = int(v)
        c = CellInfo(name, addr, row, col, value=None if formula else v, formula=formula,
                     number_format=fmt or "General", is_input=is_input, critical=critical)
        for k, val in json.loads(style or "{}").items():
            setattr(c, k, val)
        cells[(name, addr)] = c
    return TemplateModel(sheets, cells)


def add_template(domain: Domain, name: str, filename: str, data: bytes, config: dict | None = None,
                 currency_code="XOF", amount_unit=1000, activate=True, notes=None) -> BPTemplate:
    sheets, cells = validate_template_file(data)
    version = max([t.version for t in domain.templates] or [0]) + 1
    tpl = BPTemplate(domain=domain, name=name, version=version, currency_code=currency_code,
                     amount_unit=amount_unit, notes=notes, is_active=False, revision=0)
    tpl.set_file(filename, data)
    tpl.config = config or {}
    db.session.add(tpl)
    store_definition(tpl, sheets, cells)
    if activate:
        for t in domain.templates:
            t.is_active = False
        tpl.is_active = True
    return tpl


# ---------------------------------------------------------------------------
# Clients et business plans
# ---------------------------------------------------------------------------
def next_client_code(company: Company) -> str:
    prefix = company.client_code_prefix or "CLI"
    n = Client.query.filter_by(company_id=company.id).count() + 1
    while True:
        code = f"{prefix}{n:04d}"
        if not Client.query.filter_by(company_id=company.id, code=code).first():
            return code
        n += 1


def create_client(company: Company, domain: Domain, bp_name: str, user=None, **fields) -> Client:
    """Crée le client puis génère automatiquement son premier business plan
    à partir du modèle prédéfini du domaine d'activité."""
    template = domain.active_template
    if template is None:
        raise BusinessError(
            f"Le domaine « {domain.name} » n'a pas encore de modèle de business plan. "
            "Importez-en un depuis Paramétrage › Domaines d'activité."
        )
    if company.allowed_domains and domain not in company.allowed_domains:
        raise BusinessError("Ce domaine d'activité n'est pas ouvert pour cette société.")
    code = (fields.pop("code", None) or "").strip() or next_client_code(company)
    if Client.query.filter_by(company_id=company.id, code=code).first():
        raise BusinessError(f"Le code client « {code} » existe déjà dans cette société.")
    currency_id = fields.pop("currency_id", None) or company.base_currency_id
    client = Client(company=company, domain=domain, code=code, currency_id=currency_id,
                    created_by=user, **fields)
    db.session.add(client)
    db.session.flush()
    create_business_plan(client, bp_name or f"Business plan {client.name}", user=user)
    audit("client.create", client, {"nom": client.name, "domaine": domain.name}, company_id=company.id)
    return client


def create_business_plan(client: Client, name: str, user=None, copy_from: BusinessPlan | None = None,
                         template: BPTemplate | None = None, description: str | None = None) -> BusinessPlan:
    if copy_from is not None:
        template = copy_from.template
    template = template or client.domain.active_template
    if template is None:
        raise BusinessError("Aucun modèle actif pour ce domaine d'activité.")
    same_name = [bp.version for bp in client.business_plans if bp.name == name]
    bp = BusinessPlan(
        client=client,
        template=template,
        name=name.strip(),
        version=(max(same_name) + 1) if same_name else 1,
        status=client.company.bp_status_on_create or "brouillon",
        currency_id=(copy_from.currency_id if copy_from else client.currency_id),
        description=description,
        parent=copy_from,
        created_by=user,
        updated_by=user,
    )
    db.session.add(bp)
    if copy_from is not None:
        for v in copy_from.values:
            nv = BPValue(bp=bp, sheet=v.sheet, cell=v.cell, num_value=v.num_value, text_value=v.text_value)
            db.session.add(nv)
        bp.structure_json = copy_from.structure_json
        bp.document_md = copy_from.document_md
    db.session.flush()
    audit("bp.create", bp, {"nom": bp.name, "version": bp.version, "copie_de": copy_from.id if copy_from else None},
          company_id=client.company_id)
    return bp


def parse_input(raw: str):
    """Analyse une saisie utilisateur (format français accepté)."""
    if raw is None:
        return None
    s = str(raw).strip().replace(" ", "").replace(" ", "").replace(" ", "")
    if s == "":
        return None
    pct = s.endswith("%")
    if pct:
        s = s[:-1]
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".") else s.replace(",", "")
    else:
        s = s.replace(",", ".")
    try:
        v = float(s)
    except ValueError:
        return str(raw).strip()
    if pct:
        v = v / 100
    return int(v) if v.is_integer() and abs(v) < 1e15 and not pct else v


def save_inputs(bp: BusinessPlan, sheet: str, submitted: dict, user=None) -> int:
    """Enregistre les cellules saisies d'une feuille. ``submitted`` : {adresse: texte saisi}.

    Une valeur identique à celle du modèle supprime la surcharge ; une cellule
    vide sur une formule rétablit la formule.
    """
    if bp.is_locked:
        raise BusinessError("Ce business plan est validé ou archivé : créez une nouvelle version pour le modifier.")
    model = bp_model(bp)
    linked = market_links(bp)
    existing = {(v.sheet, v.cell): v for v in bp.values}
    changed = 0
    for addr, raw in submitted.items():
        cell = model.cells.get((sheet, addr))
        if cell is None or not cell.is_input:
            continue
        key = (sheet, addr)
        val = parse_input(raw)
        default = cell.value if cell.formula is None else None
        is_default = (cell.formula is not None and val is None) or (
            cell.formula is None and _same(val, default)
        )
        if key in linked:  # cellule liée à la BCE : vide (ou taux du jour) => retour au lien
            is_default = val is None or _same(val, linked[key]["value"])
        cur = existing.get(key)
        if is_default:
            if cur is not None:
                db.session.delete(cur)
                changed += 1
            continue
        if isinstance(val, str):
            raise BusinessError(f"Valeur non numérique en {sheet}!{addr} : « {raw} »")
        if cur is None:
            cur = BPValue(bp=bp, sheet=sheet, cell=addr)
            db.session.add(cur)
        elif _same(cur.get(), val):
            continue
        cur.set(val)
        changed += 1
    if changed:
        bp.updated_by = user
        bp.updated_at = utcnow()
        audit("bp.update", bp, {"feuille": sheet, "cellules": changed}, company_id=bp.client.company_id)
    return changed


def _same(a, b):
    if a is None or b is None:
        return a is None and b is None
    try:
        return abs(float(a) - float(b)) <= 1e-9 * max(1.0, abs(float(a)), abs(float(b)))
    except (TypeError, ValueError):
        return a == b


# ---------------------------------------------------------------------------
# Calcul et restitution
# ---------------------------------------------------------------------------
def placeholder_context(bp: BusinessPlan) -> dict:
    c = bp.client
    return {
        "client.nom": c.name,
        "client.code": c.code,
        "client.ville": c.city or "",
        "client.pays": c.country or "",
        "bp.nom": bp.name,
        "bp.version": bp.version,
        "bp.statut": bp.status_label,
        "societe.nom": c.company.name,
        "devise": bp.currency.code,
        "domaine": c.domain.name,
        "date": date.today().strftime("%d/%m/%Y"),
    }


def market_links(bp: BusinessPlan) -> dict:
    """Cellules liées à un taux de marché (BCE) : {(feuille, adresse): {valeur, date, ...}}.

    Paramètre du modèle : ``"market_links": [{"ref": "Hypothèses!C10", "source": "BCE",
    "pair": "EUR/USD", "inverse": true, "label": "..."}]`` (``inverse`` : euros pour 1 dollar).
    """
    from . import ecb

    out = {}
    for link in bp_config(bp).get("market_links", []) or []:
        if (link.get("source") or "BCE").upper() != "BCE" or not link.get("ref"):
            continue
        value, q = ecb.pair_value(link.get("pair", ""), bool(link.get("inverse")))
        if value is None:
            continue
        sheet, addr = split_ref(link["ref"], "")
        out[(sheet, addr)] = {"value": value, "rate": q.rate, "date": q.rate_date, "pair": link.get("pair"),
                              "inverse": bool(link.get("inverse")), "label": link.get("label") or link.get("pair")}
    return out


def compute(bp: BusinessPlan):
    """Calcule le business plan. Les cellules liées à la BCE prennent le dernier taux publié,
    sauf si l'utilisateur y a saisi une valeur (la saisie l'emporte)."""
    model = bp_model(bp)
    overrides = {k: v["value"] for k, v in market_links(bp).items()}
    overrides.update(bp.overrides())
    return model, model.evaluate(overrides), overrides


def freeze_market_links(bp: BusinessPlan) -> int:
    """Fige en saisie la valeur des cellules liées (à la validation d'un business plan)."""
    manual = bp.overrides()
    n = 0
    for (sheet, addr), info in market_links(bp).items():
        if (sheet, addr) not in manual:
            v = BPValue(bp=bp, sheet=sheet, cell=addr)
            v.set(info["value"])
            db.session.add(v)
            n += 1
    return n


def range_values(values: dict, ref: str):
    sheet, addr = split_ref(ref, "")
    try:
        cells = expand_range(addr)
    except XLError:
        return []
    out = []
    for row in cells:
        for c in row:
            v = values.get((sheet, c))
            out.append(None if isinstance(v, XLError) else v)
    return out


def kpis(bp: BusinessPlan, values: dict, display_currency: str | None = None) -> list[dict]:
    tpl = bp.template
    cfg = bp_config(bp)
    unit_label = cfg.get("unit_label", "")
    company = bp.client.company
    out = []
    for k in cfg.get("kpis", []):
        vals = range_values(values, k.get("ref", ""))
        v = vals[0] if vals else None
        raw = values.get(tuple(split_ref(k.get("ref", "A1"), "")), None)
        kind = k.get("kind", "number")
        if isinstance(raw, XLError):
            txt = raw.code
        elif kind == "pct":
            txt = format_value(v, "0.0%") if isinstance(v, (int, float)) else (v or "–")
        elif kind == "ratio":
            txt = format_value(v, "0.00") if isinstance(v, (int, float)) else (v or "–")
        elif kind == "money":
            txt = (format_value(v, "#,##0") + f" {unit_label}") if isinstance(v, (int, float)) else (v or "–")
        else:
            txt = format_value(v, "#,##0.##") if isinstance(v, (int, float)) else (v or "–")
        item = {"label": k.get("label"), "ref": k.get("ref"), "kind": kind, "value": v, "text": txt}
        if kind == "money" and isinstance(v, (int, float)) and display_currency and display_currency != tpl.currency_code:
            conv = company.convert(v * (tpl.amount_unit or 1), tpl.currency_code, display_currency)
            item["converted"] = None if conv is None else human_amount(conv, display_currency)
        out.append(item)
    return out


def human_amount(v: float, code: str) -> str:
    a = abs(v)
    if a >= 1e9:
        s = format_value(v / 1e9, "#,##0.00") + " Md"
    elif a >= 1e6:
        s = format_value(v / 1e6, "#,##0.00") + " M"
    elif a >= 1e3:
        s = format_value(v / 1e3, "#,##0.0") + " k"
    else:
        s = format_value(v, "#,##0.00")
    return f"{s} {code}"


def chart_data(bp: BusinessPlan, values: dict) -> dict | None:
    cfg = bp_config(bp).get("chart")
    if not cfg:
        return None
    cats = [str(x) if x is not None else "" for x in range_values(values, cfg.get("categories", ""))]
    series = []
    for s in cfg.get("series", []):
        data = [v if isinstance(v, (int, float)) and not isinstance(v, bool) else None
                for v in range_values(values, s.get("range", ""))]
        series.append({"label": s.get("label"), "data": data})
    return {"categories": cats, "series": series, "unit": bp.template.config.get("unit_label", "")}


def sheet_grid(bp: BusinessPlan, model: TemplateModel, values: dict, overrides: dict, sheet_name: str):
    """Prépare l'affichage HTML d'une feuille (lignes, colonnes, styles)."""
    info = model.sheet(sheet_name)
    if info is None:
        return None
    ctx = placeholder_context(bp)
    text_cells = bp_config(bp).get("text_cells", {})
    manual = bp.overrides()
    covered = {}
    for (r1, c1, r2, c2) in info.merged:
        for r in range(r1, r2 + 1):
            for c in range(c1, c2 + 1):
                covered[(r, c)] = (r1, c1)
    spans = {(r1, c1): (r2 - r1 + 1, c2 - c1 + 1) for (r1, c1, r2, c2) in info.merged}
    max_col = min(info.max_col, 40)
    max_row = min(info.max_row, 2000)
    from openpyxl.utils.cell import get_column_letter

    cols = []
    for ci in range(1, max_col + 1):
        letter = get_column_letter(ci)
        if letter in info.hidden_cols:
            continue
        w = info.col_widths.get(letter, 9.0)
        cols.append({"index": ci, "letter": letter, "width": int(min(w, 110) * 7 + 10)})
    rows = []
    for r in range(1, max_row + 1):
        if r in info.hidden_rows:
            continue
        cells = []
        empty = True
        for col in cols:
            ci = col["index"]
            if (r, ci) in covered and covered[(r, ci)] != (r, ci):
                continue
            addr = f"{col['letter']}{r}"
            meta = model.cells.get((sheet_name, addr))
            v = values.get((sheet_name, addr))
            label_override = text_cells.get(f"{sheet_name}!{addr}")
            if label_override:
                v = label_override
            if isinstance(v, str) and "{{" in v:
                v = fill_placeholders(v, ctx)
            cell = {
                "addr": addr,
                "text": format_value(v, meta.number_format if meta else "General"),
                "span": spans.get((r, ci)),
                "meta": meta,
                "input": bool(meta and meta.is_input),
                "overridden": (sheet_name, addr) in manual,
                "error": isinstance(v, XLError),
                "numeric": isinstance(v, (int, float)) and not isinstance(v, bool),
            }
            if cell["input"]:
                raw = overrides.get((sheet_name, addr), v)
                cell["raw"] = "" if raw is None or isinstance(raw, XLError) else _raw_text(raw, meta.number_format)
                cell["formula"] = meta.formula
            if cell["text"] != "" or cell["input"] or (meta and meta.fill):
                empty = False
            cells.append(cell)
        rows.append({"index": r, "cells": cells, "empty": empty})
    # retire les lignes vides en fin de feuille
    while rows and rows[-1]["empty"]:
        rows.pop()
    return {"name": sheet_name, "cols": cols, "rows": rows, "width": 42 + sum(c["width"] for c in cols)}


def _raw_text(v, number_format="General"):
    txt = _raw_text0(v, number_format)
    m = re.match(r"^(-?)(\d{4,})(.*)$", txt)
    if m:  # séparateur de milliers pour la lisibilité (« 46 080 »)
        ip = m.group(2)
        groups = []
        while len(ip) > 3:
            groups.insert(0, ip[-3:])
            ip = ip[:-3]
        groups.insert(0, ip)
        txt = m.group(1) + " ".join(groups) + m.group(3)
    return txt


def _raw_text0(v, number_format="General"):
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, float):
        if "%" in (number_format or "").split(";")[0]:
            s = f"{v * 100:.6f}".rstrip("0").rstrip(".")
            return s.replace(".", ",") + "%"
        s = f"{v:.10f}".rstrip("0").rstrip(".")
        return s.replace(".", ",")
    if isinstance(v, int) and "%" in (number_format or "").split(";")[0]:
        return f"{v * 100}%"
    return str(v)


# ---------------------------------------------------------------------------
# Export Excel
# ---------------------------------------------------------------------------
def export_bp(bp: BusinessPlan, mode: str = "formules", display_currency: str | None = None) -> bytes:
    model, values, overrides = compute(bp)
    ctx = placeholder_context(bp)
    data = model.export(overrides, ctx, values if mode == "valeurs" else None,
                        text_cells=bp_config(bp).get("text_cells", {}))
    wb = openpyxl.load_workbook(io.BytesIO(data))
    if bp.client.company.export_include_cover:
        _add_cover(wb, bp, values, display_currency, formulas=(mode != "valeurs"))
    wb.calculation.fullCalcOnLoad = True
    wb.properties.title = f"{bp.client.name} – {bp.name} v{bp.version}"
    wb.properties.creator = "ERP Kode eBPx"
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def _quote(sheet):
    return "'" + sheet.replace("'", "''") + "'"


def _add_cover(wb, bp: BusinessPlan, values: dict, display_currency: str | None, formulas: bool):
    title = "Page de garde"
    if title in wb.sheetnames:
        del wb[title]
    ws = wb.create_sheet(title, 0)
    c = bp.client
    company = c.company
    big = Font(bold=True, size=16, color="FF1F3864")
    bold = Font(bold=True)
    head = PatternFill("solid", fgColor="FF1F3864")
    white = Font(bold=True, color="FFFFFFFF")
    ws["A1"] = f"BUSINESS PLAN – {c.name.upper()}"
    ws["A1"].font = big
    ws["A2"] = f"{bp.name} · version {bp.version} · {bp.status_label}"
    rows = [
        ("Société", company.name),
        ("Client", f"{c.name} ({c.code})"),
        ("Domaine d'activité", c.domain.name),
        ("Modèle", str(bp.template)),
        ("Devise du business plan", f"{bp.currency.code} – {bp.currency.name}"),
        ("Unité des montants", bp.template.config.get("unit_label", "")),
        ("Édité le", datetime.now().strftime("%d/%m/%Y %H:%M")),
        ("Édité par", str(current_user) if getattr(current_user, "is_authenticated", False) else ""),
    ]
    r = 4
    for k, v in rows:
        ws.cell(r, 1, k).font = bold
        ws.cell(r, 2, v)
        r += 1
    r += 1
    tpl = bp.template
    conv_code = display_currency if display_currency and display_currency != tpl.currency_code else None
    headers = ["Indicateur clé", f"Valeur ({tpl.config.get('unit_label', tpl.currency_code)})"]
    if conv_code:
        headers.append(f"Contre-valeur en {conv_code}")
    for i, h in enumerate(headers, start=1):
        cell = ws.cell(r, i, h)
        cell.fill, cell.font = head, white
    r += 1
    rate = company.rate(tpl.currency_code, conv_code) if conv_code else None
    for k in bp_config(bp).get("kpis", []):
        sheet, addr = split_ref(k["ref"], "")
        ws.cell(r, 1, k["label"])
        v = values.get((sheet, addr))
        if formulas and sheet in wb.sheetnames:
            ws.cell(r, 2, f"={_quote(sheet)}!{addr}")
        else:
            ws.cell(r, 2, v.code if isinstance(v, XLError) else v)
        kind = k.get("kind")
        ws.cell(r, 2).number_format = {"pct": "0.0%", "ratio": "0.00", "money": "#,##0"}.get(kind, "#,##0.0")
        if conv_code and kind == "money":
            if rate is None:
                ws.cell(r, 3, "taux de change non défini")
            else:
                ws.cell(r, 3, f"=B{r}*{tpl.amount_unit or 1}*{rate}" if formulas else
                        (v * (tpl.amount_unit or 1) * rate if isinstance(v, (int, float)) else None))
                ws.cell(r, 3).number_format = "#,##0"
        r += 1
    if conv_code and rate is not None:
        r += 1
        ws.cell(r, 1, f"Taux appliqué : 1 {tpl.currency_code} = {rate:.6g} {conv_code} (paramétrage {company.name})").font = Font(italic=True)
    ws.column_dimensions["A"].width = 48
    ws.column_dimensions["B"].width = 30
    ws.column_dimensions["C"].width = 30
    for row in ws.iter_rows(min_row=1, max_row=r):
        for cell in row:
            cell.alignment = Alignment(vertical="center")
    wb.active = 0


# ---------------------------------------------------------------------------
# Initialisation des données de référence
# ---------------------------------------------------------------------------
DEFAULT_CURRENCIES = [
    ("XOF", "Franc CFA (UEMOA)", "FCFA", 0),
    ("XAF", "Franc CFA (CEMAC)", "FCFA", 0),
    ("EUR", "Euro", "€", 2),
    ("USD", "Dollar américain", "$", 2),
    ("GBP", "Livre sterling", "£", 2),
    ("GHS", "Cedi ghanéen", "GH₵", 2),
    ("NGN", "Naira nigérian", "₦", 2),
    ("CNY", "Yuan chinois", "¥", 2),
    ("MAD", "Dirham marocain", "MAD", 2),
    ("GNF", "Franc guinéen", "FG", 0),
    ("LRD", "Dollar libérien", "L$", 2),
]


def currency(code: str) -> Currency | None:
    return Currency.query.filter_by(code=code).first()


# ---------------------------------------------------------------------------
# Écran natif d'un onglet : sections, lignes, saisies
# ---------------------------------------------------------------------------
def _notes_cols(model: TemplateModel, sheet: str) -> set:
    cache = model.__dict__.setdefault("_notes_cache", {})
    if sheet not in cache:
        from .engine.workbook import note_columns

        cache[sheet] = note_columns(model, sheet)
    return cache[sheet]


def sheet_view(bp: BusinessPlan, model: TemplateModel, values: dict, overrides: dict, sheet_name: str):
    """Structure d'affichage « métier » d'un onglet : titre, sections, tableaux."""
    info = model.sheet(sheet_name)
    if info is None:
        return None
    ctx = placeholder_context(bp)
    text_cells = bp_config(bp).get("text_cells", {})
    notes = _notes_cols(model, sheet_name)
    added = added_row_info(bp, model, sheet_name)
    linked = {addr: info for (s, addr), info in market_links(bp).items() if s == sheet_name}
    manual = bp.overrides()
    by_row: dict = {}
    for (s, addr), c in model.cells.items():
        if s == sheet_name:
            by_row.setdefault(c.row, {})[c.col] = c
    merges = {}
    covered = set()
    for (r1, c1, r2, c2) in info.merged:
        merges[(r1, c1)] = (r2, c2)
        for r in range(r1, r2 + 1):
            for cc in range(c1, c2 + 1):
                if (r, cc) != (r1, c1):
                    covered.add((r, cc))

    def text_of(c):
        if c is None:
            return None
        v = values.get((sheet_name, c.addr))
        lab = text_cells.get(f"{sheet_name}!{c.addr}")
        if lab:
            v = lab
        if isinstance(v, str) and "{{" in v:
            v = fill_placeholders(v, ctx)
        return v

    view = {"name": sheet_name, "title": None, "subtitle": None, "blocks": [], "kind": info.kind}
    block = None
    for r in sorted(by_row):
        if r in info.hidden_rows:
            continue
        role = info.roles.get(r, "ligne")
        cells = by_row[r]
        first = min((c for c in cells.values() if c.value not in (None, "") or c.formula), key=lambda c: c.col,
                    default=None)
        if role == "vide" or first is None:
            continue
        if role in ("titre", "soustitre") and not view["blocks"] and block is None:
            view["title" if role == "titre" else "subtitle"] = text_of(first)
            continue
        if role == "section":
            block = {"title": text_of(first), "rows": [], "anchor": f"s{r}"}
            view["blocks"].append(block)
            continue
        if block is None:
            block = {"title": None, "rows": [], "anchor": f"s{r}"}
            view["blocks"].append(block)
        block["rows"].append((r, role))

    last_header: dict = {}
    for block in view["blocks"]:
        used = set()
        for r, role in block["rows"]:
            for col, c in by_row[r].items():
                if col == 1 or col in notes or (r, col) in covered:
                    continue
                if c.value not in (None, "") or c.formula or c.is_input:
                    used.add(col)
        cols = sorted(used)
        block["ncols"] = len(cols) + 1
        out_rows = []
        for r, role in block["rows"]:
            cells = by_row[r]
            a = cells.get(1)
            label = text_of(a) if a is not None and (r, 1) not in covered else None
            indent = 0
            if isinstance(label, str):
                stripped = label.lstrip(" ")
                indent = (len(label) - len(stripped)) // 3 + (a.indent if a else 0)
                label = stripped
            row_notes = [text_of(cells[c]) for c in sorted(notes) if c in cells and text_of(cells[c])]
            out_cells = []
            skip_until = 0
            label_span = 1
            if a is not None and (r, 1) in merges:
                r2, c2 = merges[(r, 1)]
                label_span = 1 + sum(1 for col in cols if col <= c2)
                skip_until = c2
            for col in cols:
                if col <= skip_until:
                    continue
                c = cells.get(col)
                if (r, col) in covered:
                    continue
                span = 1
                if (r, col) in merges:
                    _, c2 = merges[(r, col)]
                    span = sum(1 for x in cols if col <= x <= c2)
                    skip_until = c2
                if c is None:
                    out_cells.append({"empty": True, "span": span})
                    continue
                v = text_of(c)
                cell = {
                    "addr": c.addr, "span": span, "text": format_value(v, c.number_format),
                    "numeric": isinstance(v, (int, float)) and not isinstance(v, bool),
                    "error": isinstance(v, XLError), "input": c.is_input, "critical": c.critical,
                    "overridden": (sheet_name, c.addr) in manual, "formula": c.formula,
                    "bold": c.bold, "wrap": isinstance(v, str) and len(v) > 40,
                    "linked": linked.get(c.addr),
                }
                if c.is_input:
                    raw = overrides.get((sheet_name, c.addr), v)
                    if cell["linked"] and not cell["overridden"] and isinstance(raw, float):
                        raw = round(raw, 6)
                    cell["raw"] = "" if raw is None or isinstance(raw, XLError) else _raw_text(raw, c.number_format)
                out_cells.append(cell)
            has_input = any(x.get("input") for x in out_cells)
            out_rows.append({"row": r, "role": role, "label": label if label not in (None, "") else "",
                             "added": added.get(r), "can_add": role == "ligne",
                             "label_span": label_span, "indent": min(indent, 4),
                             "bold": bool(a and a.bold), "cells": out_cells, "notes": row_notes,
                             "has_input": has_input})
        # En-tête de colonnes : repris du bloc précédent s'il n'y en a pas dans ce bloc
        heads = [x for x in out_rows if x["role"] == "entete"]
        if heads:
            hr = heads[-1]["row"]
            last_header = {c.col: text_of(c) for c in by_row[hr].values()
                           if c.col in cols and isinstance(text_of(c), (str, int, float))}
        elif cols and out_rows and out_rows[0]["role"] in ("ligne", "total"):
            known = [col for col in cols if last_header.get(col) not in (None, "")]
            if len(known) >= max(2, int(0.6 * len(cols))):
                out_rows.insert(0, {"row": 0, "role": "entete", "label": "", "label_span": 1, "indent": 0,
                                    "bold": True, "notes": [], "has_input": False,
                                    "cells": [{"text": format_value(last_header.get(col)), "span": 1, "empty": False}
                                              for col in cols]})
        block["rows"] = out_rows
        block["has_input"] = any(r["has_input"] for r in out_rows)
    return view


# ---------------------------------------------------------------------------
# Lignes et champs ajoutés dans un onglet du business plan
# ---------------------------------------------------------------------------
ROW_KINDS = {
    "ligne": "Ligne calculée (formules de la ligne de référence recopiées)",
    "champ": "Champ de saisie libre (toutes les valeurs saisies)",
}


def _row_cells(model: TemplateModel, sheet: str, row: int) -> dict:
    return {c.col: c for (s, _), c in model.cells.items() if s == sheet and c.row == row}


def row_layout(model: TemplateModel, sheet: str, row: int) -> dict:
    """Colonnes de texte d'une ligne : libellé, unité, commentaire."""
    cells = _row_cells(model, sheet, row)
    notes = _notes_cols(model, sheet)
    unit = next((col for col in sorted(cells) if col > 1 and col not in notes and isinstance(cells[col].value, str)
                 and not cells[col].formula), None)
    note = min(notes) if notes else None
    return {"label": 1, "unit": unit, "note": note}


def _move_values(bp: BusinessPlan, sheet: str, start: int, delta: int, drop_row: int | None = None):
    """Décale les saisies d'un onglet : lignes >= start de ``delta`` ; supprime ``drop_row``."""
    moved = []
    for v in list(bp.values):
        if v.sheet != sheet:
            continue
        m = re.match(r"^([A-Z]+)(\d+)$", v.cell)
        if not m:
            continue
        r = int(m.group(2))
        if drop_row is not None and r == drop_row:
            db.session.delete(v)
        elif r >= start:
            moved.append((m.group(1), r + delta, v.num_value, v.text_value))
            db.session.delete(v)
    db.session.flush()  # libère les adresses avant de recréer les valeurs décalées
    for col, r, num, text in moved:
        db.session.add(BPValue(bp=bp, sheet=sheet, cell=f"{col}{r}", num_value=num, text_value=text))


def _check_editable(bp: BusinessPlan):
    if bp.is_locked:
        raise BusinessError("Ce business plan est validé ou archivé : créez une nouvelle version pour le modifier.")


def _texts(layout: dict, model: TemplateModel, sheet: str, after: int, label: str, unit: str | None,
           note: str | None) -> dict:
    ref = _row_cells(model, sheet, after).get(1)
    prefix = ""
    if ref is not None and isinstance(ref.value, str):
        prefix = ref.value[: len(ref.value) - len(ref.value.lstrip(" "))]
    texts = {"1": prefix + label.strip()}
    if layout.get("unit"):
        texts[str(layout["unit"])] = (unit or "").strip() or None
    if layout.get("note"):
        texts[str(layout["note"])] = (note or "").strip() or None
    return texts


def add_row(bp: BusinessPlan, sheet: str, after: int, label: str, kind: str = "ligne", unit: str | None = None,
            note: str | None = None, user=None) -> int:
    """Insère une ligne après la ligne ``after`` de l'onglet ; renvoie son numéro."""
    _check_editable(bp)
    model = bp_model(bp)
    info = model.sheet(sheet)
    if info is None:
        raise BusinessError("Onglet introuvable.")
    if not (label or "").strip():
        raise BusinessError("Le libellé de la ligne est obligatoire.")
    if kind not in ROW_KINDS:
        raise BusinessError("Type de ligne inconnu.")
    if info.roles.get(after) != "ligne" or not _row_cells(model, sheet, after):
        raise BusinessError("Une ligne ne peut être ajoutée qu'après une ligne de données.")
    ops = bp.structure
    prev = getattr(model, "added_rows", {}).get((sheet, after))
    prev_op = next((o for o in ops if o.get("op") == "insert" and o.get("id") == prev), None) if prev else None
    layout = dict(prev_op["cols"]) if prev_op and prev_op.get("cols") else row_layout(model, sheet, after)
    n = 1 + max([int(o["id"][1:]) for o in ops if str(o.get("id", "")).startswith("l")] or [0])
    ops.append({"op": "insert", "id": f"l{n}", "sheet": sheet, "after": after, "kind": kind,
                "cols": layout, "texts": _texts(layout, model, sheet, after, label, unit, note)})
    bp.structure = ops
    _move_values(bp, sheet, after + 1, +1)
    bp.updated_by, bp.updated_at = user, utcnow()
    audit("bp.row_add", bp, {"feuille": sheet, "apres_ligne": after, "libelle": label.strip(), "type": kind},
          company_id=bp.client.company_id)
    return after + 1


def _find_row(bp: BusinessPlan, op_id: str):
    model = bp_model(bp)
    for (sheet, row), i in getattr(model, "added_rows", {}).items():
        if i == op_id:
            return sheet, row
    raise BusinessError("Cette ligne n'existe plus.")


def edit_row(bp: BusinessPlan, op_id: str, label: str, unit: str | None = None, note: str | None = None, user=None):
    _check_editable(bp)
    if not (label or "").strip():
        raise BusinessError("Le libellé de la ligne est obligatoire.")
    sheet, row = _find_row(bp, op_id)
    ops = bp.structure
    op = next(o for o in ops if o.get("id") == op_id and o.get("op") == "insert")
    old = (op.get("texts") or {}).get("1", "")
    prefix = old[: len(old) - len(old.lstrip(" "))]
    cols = op.get("cols") or {"label": 1}
    op["texts"]["1"] = prefix + label.strip()
    if cols.get("unit"):
        op["texts"][str(cols["unit"])] = (unit or "").strip() or None
    if cols.get("note"):
        op["texts"][str(cols["note"])] = (note or "").strip() or None
    bp.structure = ops
    bp.updated_by, bp.updated_at = user, utcnow()
    audit("bp.row_edit", bp, {"feuille": sheet, "ligne": row, "libelle": label.strip()},
          company_id=bp.client.company_id)


def delete_row(bp: BusinessPlan, op_id: str, user=None):
    _check_editable(bp)
    sheet, row = _find_row(bp, op_id)
    ops = bp.structure
    if ops and ops[-1].get("op") == "insert" and ops[-1].get("id") == op_id:
        ops.pop()  # dernière opération : on l'annule simplement
    else:
        ops.append({"op": "delete", "sheet": sheet, "row": row, "id": op_id})
    bp.structure = ops
    _move_values(bp, sheet, row + 1, -1, drop_row=row)
    bp.updated_by, bp.updated_at = user, utcnow()
    audit("bp.row_delete", bp, {"feuille": sheet, "ligne": row}, company_id=bp.client.company_id)


def added_row_info(bp: BusinessPlan, model: TemplateModel, sheet: str) -> dict:
    """{ligne: {id, label, unit, note, kind}} des lignes ajoutées à l'onglet."""
    ops = {o.get("id"): o for o in bp.structure if o.get("op") == "insert"}
    out = {}
    for (s, row), i in getattr(model, "added_rows", {}).items():
        if s != sheet or i not in ops:
            continue
        op = ops[i]
        cols = op.get("cols") or {}
        t = op.get("texts") or {}
        out[row] = {"id": i, "kind": op.get("kind", "ligne"), "label": (t.get("1") or "").strip(),
                    "unit": t.get(str(cols.get("unit"))) if cols.get("unit") else None,
                    "note": t.get(str(cols.get("note"))) if cols.get("note") else None,
                    "has_unit": bool(cols.get("unit")), "has_note": bool(cols.get("note"))}
    return out


# ---------------------------------------------------------------------------
# Document rédigé du business plan (aperçu, exports PDF et Word)
# ---------------------------------------------------------------------------
def document_text(bp: BusinessPlan) -> str:
    """Texte du document : celui du business plan, sinon celui de son modèle, sinon un plan type."""
    from .presets import STARTER_DOCUMENT

    return bp.document_md or bp.template.document_md or STARTER_DOCUMENT


def _document_inputs(bp: BusinessPlan):
    model, values, overrides = compute(bp)

    def evaluate(extra: dict) -> dict:  # scénarios : surcharges du scénario par-dessus les saisies
        return model.evaluate({**overrides, **extra})

    return values, placeholder_context(bp), evaluate


def render_document(bp: BusinessPlan, fmt: str = "html", text: str | None = None, screen: bool = True):
    """Rend le document du business plan : ``html`` (aperçu), ``pdf`` ou ``docx`` (octets).

    Les tableaux, graphiques et valeurs sont recalculés à partir des données actuelles du business plan.
    """
    from . import document

    text = document_text(bp) if text is None else text
    values, ctx, evaluate = _document_inputs(bp)
    if fmt == "pdf":
        return document.to_pdf(text, values, ctx, status=bp.status, evaluate=evaluate)
    if fmt == "docx":
        return document.to_docx(text, values, ctx, evaluate=evaluate)
    return document.to_html(text, values, ctx, screen=screen, evaluate=evaluate)


def document_check(bp: BusinessPlan, text: str) -> list[str]:
    """Références introuvables ou invalides du document (affichées dans l'éditeur)."""
    from . import document
    from .document.html import render_html

    values, ctx, evaluate = _document_inputs(bp)
    doc, r = document.build(text, values, ctx, evaluate)
    render_html(doc, r)
    return list(dict.fromkeys(r.errors))


def template_document_html(template: BPTemplate, text: str) -> str:
    """Aperçu du document d'un modèle, avec les valeurs par défaut du modèle."""
    from . import document

    model = template_model(template)
    ctx = {"client.nom": "Client", "bp.nom": template.name, "domaine": template.domain.name,
           "devise": template.currency_code, "date": date.today().strftime("%d/%m/%Y")}
    return document.to_html(text, model.evaluate(), ctx, screen=True, evaluate=lambda extra: model.evaluate(extra))
