import io
import json

from flask import Blueprint, Response, abort, flash, redirect, render_template, request, send_file, url_for

from .. import presets
from ..extensions import db
from ..models import BPTemplate, BusinessPlan, Client, Currency, Domain
from ..services import BusinessError, add_template, audit, template_model
from . import form_bool, permission_required

bp = Blueprint("domains", __name__)


@bp.route("/domaines")
@permission_required("domains.manage")
def domains():
    items = Domain.query.order_by(Domain.name).all()
    counts = {d.id: Client.query.filter_by(domain_id=d.id).count() for d in items}
    return render_template("domains/list.html", domains=items, counts=counts)


@bp.route("/domaines/nouveau", methods=["GET", "POST"])
@bp.route("/domaines/<int:domain_id>", methods=["GET", "POST"])
@permission_required("domains.manage")
def domain_form(domain_id=None):
    d = db.session.get(Domain, domain_id) if domain_id else None
    if domain_id and d is None:
        abort(404)
    if request.method == "POST":
        code = request.form.get("code", "").strip().upper()
        name = request.form.get("name", "").strip()
        if not code or not name:
            flash("Le code et le nom du domaine sont obligatoires.", "danger")
            return redirect(request.url)
        if Domain.query.filter(Domain.code == code, Domain.id != (d.id if d else 0)).first():
            flash("Ce code de domaine existe déjà.", "danger")
            return redirect(request.url)
        is_new = d is None
        if is_new:
            d = Domain()
            db.session.add(d)
        d.code, d.name = code, name
        d.description = request.form.get("description", "").strip() or None
        d.active = form_bool(request.form, "active") if not is_new else True
        db.session.flush()
        if is_new and form_bool(request.form, "init_generic"):
            add_template(d, f"Business plan – {name}", "modele_generique.xlsx", presets.build_generic_workbook(),
                         presets.GENERIQUE["config"], presets.GENERIQUE["currency_code"],
                         presets.GENERIQUE["amount_unit"])
        audit("domain.create" if is_new else "domain.update", d, {"nom": d.name})
        db.session.commit()
        flash("Domaine d'activité enregistré.", "success")
        return redirect(url_for("domains.domain_form", domain_id=d.id))
    usage = {}
    if d is not None:
        for t in d.templates:
            usage[t.id] = BusinessPlan.query.filter_by(template_id=t.id).count()
    return render_template("domains/form.html", d=d, usage=usage,
                           currencies=Currency.query.filter_by(active=True).order_by(Currency.code).all())


@bp.route("/domaines/<int:domain_id>/modeles", methods=["POST"])
@permission_required("domains.manage")
def upload_template(domain_id):
    d = db.session.get(Domain, domain_id) or abort(404)
    f = request.files.get("file")
    if f is None or not f.filename:
        flash("Choisissez un classeur Excel (.xlsx).", "danger")
        return redirect(url_for("domains.domain_form", domain_id=d.id))
    if not f.filename.lower().endswith((".xlsx", ".xlsm")):
        flash("Format accepté : .xlsx ou .xlsm.", "danger")
        return redirect(url_for("domains.domain_form", domain_id=d.id))
    data = f.read()
    # Reprend la configuration du modèle actif (indicateurs, graphique) si elle existe
    prev = d.active_template
    config = prev.config if prev else {}
    if not prev and d.code == presets.CAOUTCHOUC["code"]:
        config = presets.CAOUTCHOUC["config"]
    try:
        tpl = add_template(
            d,
            request.form.get("name", "").strip() or f"Modèle {d.name}",
            f.filename,
            data,
            config,
            request.form.get("currency_code") or (prev.currency_code if prev else "XOF"),
            int(request.form.get("amount_unit") or (prev.amount_unit if prev else 1000)),
            activate=form_bool(request.form, "activate"),
            notes=request.form.get("notes") or None,
        )
    except BusinessError as e:
        flash(str(e), "danger")
        return redirect(url_for("domains.domain_form", domain_id=d.id))
    db.session.flush()
    model = template_model(tpl)
    audit("template.upload", tpl, {"domaine": d.name, "fichier": f.filename, "version": tpl.version})
    db.session.commit()
    flash(
        f"Modèle v{tpl.version} importé : {len(model.sheets)} feuilles, {len(model.formulas)} formules, "
        f"{len(model.input_cells())} cellules de saisie.",
        "success",
    )
    return redirect(url_for("domains.domain_form", domain_id=d.id))


@bp.route("/modeles/<int:template_id>", methods=["GET", "POST"])
@permission_required("domains.manage")
def template_form(template_id):
    t = db.session.get(BPTemplate, template_id) or abort(404)
    model = template_model(t)
    if request.method == "POST":
        try:
            cfg = json.loads(request.form.get("config_json") or "{}")
            if not isinstance(cfg, dict):
                raise ValueError("objet JSON attendu")
        except ValueError as e:
            flash(f"Configuration JSON invalide : {e}", "danger")
            return render_template("domains/template.html", t=t, model=model, stats=_stats(model),
                                   config_text=request.form.get("config_json"))
        t.config = cfg
        t.name = request.form.get("name", "").strip() or t.name
        t.currency_code = request.form.get("currency_code") or t.currency_code
        t.amount_unit = int(request.form.get("amount_unit") or t.amount_unit)
        t.notes = request.form.get("notes") or None
        if form_bool(request.form, "activate") and not t.is_active:
            for o in t.domain.templates:
                o.is_active = False
            t.is_active = True
        audit("template.update", t, {"version": t.version})
        db.session.commit()
        flash("Modèle enregistré.", "success")
        return redirect(url_for("domains.template_form", template_id=t.id))
    return render_template("domains/template.html", t=t, model=model, config_text=t.config_json, stats=_stats(model),
                           currencies=Currency.query.filter_by(active=True).order_by(Currency.code).all())


@bp.route("/modeles/<int:template_id>/telecharger")
@permission_required("domains.manage")
def download_template(template_id):
    t = db.session.get(BPTemplate, template_id) or abort(404)
    return send_file(io.BytesIO(t.file_data), as_attachment=True, download_name=t.filename,
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@bp.route("/modeles/<int:template_id>/supprimer", methods=["POST"])
@permission_required("domains.manage")
def delete_template(template_id):
    t = db.session.get(BPTemplate, template_id) or abort(404)
    did = t.domain_id
    if BusinessPlan.query.filter_by(template_id=t.id).count():
        flash("Des business plans utilisent ce modèle : il ne peut pas être supprimé (désactivez-le).", "danger")
    else:
        db.session.delete(t)
        audit("template.delete", t)
        db.session.commit()
        flash("Modèle supprimé.", "success")
    return redirect(url_for("domains.domain_form", domain_id=did))


def _stats(model):
    return [(s.name, sum(1 for k in model.formulas if k[0] == s.name), len(model.input_cells(s.name)))
            for s in model.sheets]


# ---------------------------------------------------------------------------
# Éditeur du modèle : onglets, lignes, cellules
# ---------------------------------------------------------------------------
def _formula_ok(text: str, sheet: str) -> str | None:
    """Renvoie un message d'erreur si la formule ne peut pas être analysée."""
    from ..engine.formula import _Parser

    try:
        _Parser(text, sheet).parse()
    except Exception:
        return f"Formule invalide : {text}"
    return None


@bp.route("/modeles/<int:template_id>/onglets/<path:sheet>", methods=["GET", "POST"])
@permission_required("domains.manage")
def template_sheet(template_id, sheet):
    from openpyxl.utils.cell import column_index_from_string, coordinate_from_string

    from ..engine.workbook import ROW_ROLES
    from ..models import TemplateCell, TemplateSheet
    from ..services import parse_input

    t = db.session.get(BPTemplate, template_id) or abort(404)
    ts = TemplateSheet.query.filter_by(template_id=t.id, name=sheet).first() or abort(404)
    if request.method == "POST":
        f = request.form
        errors, changed = [], 0
        roles = ts.roles
        for k, v in f.items():
            if k.startswith("role_"):
                r = int(k[5:])
                if v in ROW_ROLES and roles.get(r) != v:
                    roles[r] = v
                    changed += 1
        ts.roles = roles
        if f.get("kind") in ("texte", "saisie", "calcul"):
            ts.kind = f["kind"]
        cells = {c.addr: c for c in ts.cells}
        submitted = {k[2:]: v for k, v in f.items() if k.startswith("v_")}
        toggles = {k[4:]: v == "1" for k, v in f.items() if k.startswith("tog_")}
        new_addr = f.get("new_addr", "").strip().upper()
        if new_addr:
            submitted[new_addr] = f.get("new_value", "")
            toggles[new_addr] = bool(f.get("new_input"))
        for addr in sorted(set(submitted) | set(toggles)):
            try:
                col_letter, row = coordinate_from_string(addr)
            except ValueError:
                errors.append(f"Adresse invalide : {addr}")
                continue
            c = cells.get(addr)
            if c is None:
                if submitted.get(addr, "").strip() == "":
                    continue
                c = TemplateCell(sheet=ts, addr=addr, row=row, col=column_index_from_string(col_letter),
                                 number_format="General", style_json="{}", is_input=False, critical=False)
                db.session.add(c)
                cells[addr] = c
            if addr in submitted:
                raw = submitted[addr].strip()
                if raw.startswith("="):
                    err = _formula_ok(raw, ts.name)
                    if err:
                        errors.append(f"{addr} : {err}")
                        continue
                    c.formula, c.num_value, c.text_value = raw, None, None
                else:
                    val = parse_input(raw)
                    c.formula = None
                    if isinstance(val, (int, float)) and not (c.text_value is not None and c.num_value is None
                                                               and raw == c.text_value):
                        c.num_value, c.text_value = float(val), None
                    else:
                        c.num_value, c.text_value = None, (raw or None)
                changed += 1
            if addr in toggles:
                c.is_input = toggles[addr] and (c.formula is not None or c.num_value is not None)
                changed += 1
            if c.row > ts.max_row:
                ts.max_row = c.row
            if c.col > ts.max_col:
                ts.max_col = c.col
        if errors:
            db.session.rollback()
            for e in errors[:10]:
                flash(e, "danger")
            return redirect(request.url)
        if changed:
            t.revision = (t.revision or 0) + 1
            audit("template.edit", t, {"onglet": ts.name, "modifications": changed})
        db.session.commit()
        flash(f"{changed} modification(s) enregistrée(s) — elles s'appliquent aux business plans qui utilisent ce modèle."
              if changed else "Aucune modification.", "success" if changed else "info")
        return redirect(request.url)
    # Affichage : une ligne par n° de ligne, cellules triées
    by_row = {}
    for c in sorted(ts.cells, key=lambda c: (c.row, c.col)):
        if c.formula is None and c.num_value is None and not c.text_value:
            continue  # cellule de mise en forme seule
        by_row.setdefault(c.row, []).append(c)
    roles = ts.roles
    usage = BusinessPlan.query.filter_by(template_id=t.id).count()
    return render_template("domains/template_sheet.html", t=t, ts=ts, by_row=by_row, roles=roles,
                           role_labels=ROW_ROLES, usage=usage)


@bp.route("/modeles/<int:template_id>/dupliquer", methods=["POST"])
@permission_required("domains.manage")
def duplicate_template(template_id):
    """Crée une nouvelle version du modèle (copie de sa définition) pour la modifier sans toucher l'existant."""
    from ..services import store_definition, template_model

    t = db.session.get(BPTemplate, template_id) or abort(404)
    model = template_model(t)
    version = max(x.version for x in t.domain.templates) + 1
    nt = BPTemplate(domain=t.domain, name=t.name, version=version, currency_code=t.currency_code,
                    amount_unit=t.amount_unit, notes=f"Copie de la v{t.version}", is_active=False, revision=0)
    nt.set_file(t.filename, t.file_data)
    nt.config_json = t.config_json
    nt.document_md = t.document_md
    db.session.add(nt)
    store_definition(nt, model.sheets, model.cells)
    audit("template.duplicate", nt, {"source": t.id, "version": version})
    db.session.commit()
    flash(f"Version v{version} créée (inactive). Modifiez-la puis activez-la : les nouveaux business plans l'utiliseront.",
          "success")
    return redirect(url_for("domains.template_form", template_id=nt.id))


@bp.route("/modeles/<int:template_id>/document", methods=["GET", "POST"])
@permission_required("domains.manage")
def template_document(template_id):
    """Document rédigé type du modèle : repris par les business plans qui n'ont pas leur propre texte."""
    t = db.session.get(BPTemplate, template_id) or abort(404)
    if request.method == "POST":
        if request.form.get("action") == "vider":
            t.document_md = None
        else:
            t.document_md = (request.form.get("contenu") or "").replace("\r\n", "\n") or None
        audit("template.document", t, {"version": t.version})
        db.session.commit()
        flash("Document du modèle enregistré.", "success")
        return redirect(url_for("domains.template_document", template_id=t.id))
    return render_template("domains/template_document.html", t=t,
                           content=t.document_md or presets.STARTER_DOCUMENT)


@bp.route("/modeles/<int:template_id>/document/apercu")
@permission_required("domains.manage")
def template_document_preview(template_id):
    from ..services import template_document_html

    t = db.session.get(BPTemplate, template_id) or abort(404)
    return Response(template_document_html(t, t.document_md or presets.STARTER_DOCUMENT), mimetype="text/html")
