import io
import json

from flask import Blueprint, abort, flash, redirect, render_template, request, send_file, url_for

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
