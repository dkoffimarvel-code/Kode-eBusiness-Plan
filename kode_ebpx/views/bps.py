import io
import re

from flask import Blueprint, abort, flash, g, redirect, render_template, request, send_file, url_for
from flask_login import current_user

from ..extensions import db
from ..models import BP_STATUSES, BusinessPlan, Client, Currency
from ..services import (ROW_KINDS, BusinessError, add_row, audit, chart_data, compute, create_business_plan,
                        delete_row, edit_row, export_bp, freeze_market_links, kpis, save_inputs, sheet_grid, sheet_view)
from . import check_company, permission_required

bp = Blueprint("bps", __name__)


def _get(bp_id) -> BusinessPlan:
    b = db.session.get(BusinessPlan, bp_id) or abort(404)
    check_company(b.client.company_id)
    return b


def _currencies():
    return Currency.query.filter_by(active=True).order_by(Currency.code).all()


@bp.route("/business-plans")
@permission_required("bp.view")
def bp_list():
    q = BusinessPlan.query.join(Client).filter(Client.company_id == g.company.id)
    status = request.args.get("statut")
    if status:
        q = q.filter(BusinessPlan.status == status)
    return render_template("bps/list.html", bps=q.order_by(BusinessPlan.updated_at.desc()).all(),
                           statuses=BP_STATUSES, status=status)


@bp.route("/bp/<int:bp_id>")
@permission_required("bp.view")
def overview(bp_id):
    b = _get(bp_id)
    model, values, overrides = compute(b)
    display = request.args.get("devise") or (b.currency.code if b.currency.code != b.template.currency_code else None)
    return render_template(
        "bps/overview.html", b=b, model=model, kpis=kpis(b, values, display), chart=chart_data(b, values),
        n_overrides=len(overrides), display=display, statuses=BP_STATUSES,
        currencies=Currency.query.filter_by(active=True).order_by(Currency.code).all(),
        errors=sum(1 for k in model.formulas if type(values.get(k)).__name__ == "XLError"),
    )


@bp.route("/bp/<int:bp_id>/feuille/<path:sheet>", methods=["GET", "POST"])
@permission_required("bp.view")
def sheet(bp_id, sheet):
    b = _get(bp_id)
    if request.method == "POST":
        if "bp.edit" not in g.perms:
            abort(403)
        submitted = {k[2:]: v for k, v in request.form.items() if k.startswith("c_")}
        try:
            n = save_inputs(b, sheet, submitted, user=current_user)
            db.session.commit()
            flash(f"{n} cellule(s) mise(s) à jour – calculs actualisés." if n else "Aucune modification.",
                  "success" if n else "info")
        except BusinessError as e:
            db.session.rollback()
            flash(str(e), "danger")
        return redirect(url_for("bps.sheet", bp_id=b.id, sheet=sheet, inputs=request.args.get("inputs"),
                                vue=request.args.get("vue")))
    model, values, overrides = compute(b)
    if model.sheet(sheet) is None:
        abort(404)
    editable = "bp.edit" in g.perms and not b.is_locked
    if request.args.get("vue") != "grille":
        return render_template("bps/sheet_native.html", b=b, model=model, sheet_name=sheet,
                               view=sheet_view(b, model, values, overrides, sheet), editable=editable,
                               currencies=_currencies(), row_kinds=ROW_KINDS,
                               new_row=request.args.get("nouvelle", type=int))
    grid = sheet_grid(b, model, values, overrides, sheet)
    only_inputs = request.args.get("inputs") == "1"
    return render_template("bps/sheet.html", b=b, model=model, grid=grid, sheet_name=sheet, currencies=_currencies(),
                           only_inputs=only_inputs, editable=("bp.edit" in g.perms and not b.is_locked))


@bp.route("/bp/<int:bp_id>/lignes/<path:sheet>", methods=["POST"])
@permission_required("bp.edit")
def row_action(bp_id, sheet):
    """Ajout, modification ou suppression d'une ligne ajoutée dans un onglet."""
    b = _get(bp_id)
    action = request.form.get("action")
    f = request.form
    anchor = None
    try:
        if action == "ajouter":
            row = add_row(b, sheet, f.get("after", type=int) or 0, f.get("label", ""), kind=f.get("kind", "ligne"),
                          unit=f.get("unit"), note=f.get("note"), user=current_user)
            db.session.commit()
            flash("Ligne ajoutée : saisissez ses valeurs puis enregistrez.", "success")
            return redirect(url_for("bps.sheet", bp_id=b.id, sheet=sheet, nouvelle=row, _anchor=f"r{row}"))
        if action == "modifier":
            edit_row(b, f.get("id", ""), f.get("label", ""), unit=f.get("unit"), note=f.get("note"),
                     user=current_user)
            anchor = f"r{f.get('row', type=int) or ''}"
            msg = "Ligne modifiée."
        elif action == "supprimer":
            delete_row(b, f.get("id", ""), user=current_user)
            msg = "Ligne supprimée – calculs actualisés."
        else:
            abort(400)
        db.session.commit()
        flash(msg, "success")
    except BusinessError as e:
        db.session.rollback()
        flash(str(e), "danger")
    return redirect(url_for("bps.sheet", bp_id=b.id, sheet=sheet, _anchor=anchor))


@bp.route("/bp/<int:bp_id>/reinitialiser/<path:sheet>", methods=["POST"])
@permission_required("bp.edit")
def reset_sheet(bp_id, sheet):
    b = _get(bp_id)
    if b.is_locked:
        flash("Business plan verrouillé.", "danger")
    else:
        n = 0
        for v in list(b.values):
            if v.sheet == sheet:
                db.session.delete(v)
                n += 1
        audit("bp.reset_sheet", b, {"feuille": sheet, "cellules": n})
        db.session.commit()
        flash(f"Feuille « {sheet} » ramenée aux valeurs du modèle ({n} cellule(s)).", "success")
    return redirect(url_for("bps.sheet", bp_id=b.id, sheet=sheet))


@bp.route("/bp/<int:bp_id>/modifications")
@permission_required("bp.view")
def changes(bp_id):
    b = _get(bp_id)
    model, values, overrides = compute(b)
    rows = []
    for v in sorted(b.values, key=lambda x: (model.sheet_names.index(x.sheet) if x.sheet in model.sheet_names
                                             else 999, int(re.sub(r"\D", "", x.cell) or 0), x.cell)):
        meta = model.cells.get((v.sheet, v.cell))
        label = model.cells.get((v.sheet, "A" + re.sub(r"\D", "", v.cell)))
        rows.append({"v": v, "meta": meta, "label": label.value if label else "",
                     "default": (meta.formula or meta.value) if meta else None})
    return render_template("bps/changes.html", b=b, rows=rows, model=model, currencies=_currencies())


@bp.route("/clients/<int:client_id>/bp/nouveau", methods=["GET", "POST"])
@permission_required("bp.edit")
def bp_new(client_id):
    c = db.session.get(Client, client_id) or abort(404)
    check_company(c.company_id)
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        src_id = request.form.get("copy_from", type=int)
        src = None
        if src_id:
            src = _get(src_id)
            if src.client_id != c.id:
                abort(400)
        if not name:
            flash("Le nom du business plan est obligatoire.", "danger")
        else:
            try:
                nb = create_business_plan(c, name, user=current_user, copy_from=src,
                                          description=request.form.get("description") or None)
                cur = request.form.get("currency_id", type=int)
                if cur:
                    nb.currency_id = cur
                db.session.commit()
            except BusinessError as e:
                db.session.rollback()
                flash(str(e), "danger")
            else:
                flash(f"Business plan « {nb.name} » v{nb.version} créé.", "success")
                return redirect(url_for("bps.overview", bp_id=nb.id))
    return render_template("bps/new.html", c=c, src_id=request.args.get("source", type=int),
                           currencies=Currency.query.filter_by(active=True).order_by(Currency.code).all())


@bp.route("/bp/<int:bp_id>/modifier", methods=["POST"])
@permission_required("bp.edit")
def bp_edit(bp_id):
    b = _get(bp_id)
    name = request.form.get("name", "").strip()
    if name:
        b.name = name
    b.description = request.form.get("description") or None
    if request.form.get("currency_id", type=int):
        b.currency_id = request.form.get("currency_id", type=int)
    audit("bp.rename", b, {"nom": b.name})
    db.session.commit()
    flash("Business plan mis à jour.", "success")
    return redirect(url_for("bps.overview", bp_id=b.id))


@bp.route("/bp/<int:bp_id>/statut", methods=["POST"])
@permission_required("bp.view")
def bp_status(bp_id):
    b = _get(bp_id)
    new = request.form.get("status")
    if new not in BP_STATUSES:
        abort(400)
    needed = "bp.validate" if new in ("valide", "archive") or b.status in ("valide", "archive") else "bp.edit"
    if needed not in g.perms:
        abort(403)
    old = b.status
    b.status = new
    frozen = 0
    if new in ("valide", "archive") and old not in ("valide", "archive"):
        frozen = freeze_market_links(b)  # le taux BCE du jour de la validation est conservé
    audit("bp.status", b, {"de": old, "vers": new, "taux_figes": frozen})
    db.session.commit()
    flash(f"Statut : {b.status_label}.", "success")
    return redirect(url_for("bps.overview", bp_id=b.id))


@bp.route("/bp/<int:bp_id>/supprimer", methods=["POST"])
@permission_required("bp.delete")
def bp_delete(bp_id):
    b = _get(bp_id)
    cid, name, version = b.client_id, b.name, b.version
    for child in BusinessPlan.query.filter_by(parent_id=b.id).all():
        child.parent_id = None  # les versions dérivées sont conservées
    audit("bp.delete", b, {"nom": b.name, "version": b.version})
    db.session.delete(b)
    db.session.commit()
    flash(f"Business plan « {name} » v{version} supprimé.", "success")
    nxt = request.form.get("next", "")
    if nxt.startswith("/") and not nxt.startswith("//") and f"/bp/{bp_id}" not in nxt:
        return redirect(nxt)
    return redirect(url_for("clients.client_view", client_id=cid))


@bp.route("/bp/<int:bp_id>/export")
@permission_required("bp.export")
def bp_export(bp_id):
    b = _get(bp_id)
    mode = request.args.get("mode", "formules")
    devise = request.args.get("devise") or None
    data = export_bp(b, mode=mode, display_currency=devise)
    audit("bp.export", b, {"mode": mode, "devise": devise})
    db.session.commit()
    safe = re.sub(r"[^\w\-]+", "_", f"BP_{b.client.name}_{b.name}_v{b.version}", flags=re.UNICODE).strip("_")
    suffix = "_valeurs" if mode == "valeurs" else ""
    return send_file(io.BytesIO(data), as_attachment=True, download_name=f"{safe}{suffix}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@bp.route("/clients/<int:client_id>/comparer")
@permission_required("bp.view")
def compare(client_id):
    c = db.session.get(Client, client_id) or abort(404)
    check_company(c.company_id)
    ids = request.args.getlist("bp", type=int) or [b.id for b in c.business_plans[:4]]
    plans = [b for b in c.business_plans if b.id in ids]
    cols = []
    for b in plans:
        _, values, _ = compute(b)
        cols.append((b, kpis(b, values)))
    labels = []
    for _, ks in cols:
        for k in ks:
            if k["label"] not in labels:
                labels.append(k["label"])
    return render_template("bps/compare.html", c=c, cols=cols, labels=labels, ids=ids)
