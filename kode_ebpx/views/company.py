from datetime import date, datetime

from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from ..extensions import db
from ..models import Company, Currency, Domain, ExchangeRate
from ..services import audit
from . import admin_required, form_bool, permission_required

bp = Blueprint("company", __name__)

COMPANY_FIELDS = ["code", "name", "legal_form", "tax_id", "address", "city", "country", "phone", "email"]


def _fill_company(c: Company, form):
    for f in COMPANY_FIELDS:
        if f in form:
            setattr(c, f, form.get(f, "").strip() or None)
    if form.get("base_currency_id"):
        c.base_currency_id = int(form["base_currency_id"])
    if form.get("amount_unit"):
        c.amount_unit = int(form["amount_unit"])
    if form.get("fiscal_year_start_month"):
        c.fiscal_year_start_month = max(1, min(12, int(form["fiscal_year_start_month"])))
    if form.get("default_horizon_years"):
        c.default_horizon_years = max(1, min(30, int(form["default_horizon_years"])))
    if form.get("client_code_prefix") is not None and "client_code_prefix" in form:
        c.client_code_prefix = (form.get("client_code_prefix") or "CLI").strip()[:10]
    if "bp_status_on_create" in form:
        c.bp_status_on_create = form.get("bp_status_on_create") or "brouillon"
    if "settings_form" in form:
        c.export_include_cover = form_bool(form, "export_include_cover")
        ids = [int(x) for x in form.getlist("domain_ids")]
        c.allowed_domains = Domain.query.filter(Domain.id.in_(ids)).all() if ids else []


# ---------------------------------------------------------------------------
# Sociétés (super-administrateur)
# ---------------------------------------------------------------------------
@bp.route("/societes")
@admin_required
def companies():
    return render_template("company/list.html", companies=Company.query.order_by(Company.name).all())


@bp.route("/societes/nouvelle", methods=["GET", "POST"])
@bp.route("/societes/<int:company_id>", methods=["GET", "POST"])
@admin_required
def company_form(company_id=None):
    c = db.session.get(Company, company_id) if company_id else None
    if company_id and c is None:
        abort(404)
    if request.method == "POST":
        code = request.form.get("code", "").strip().upper()
        if not code or not request.form.get("name", "").strip():
            flash("Le code et la raison sociale sont obligatoires.", "danger")
        elif Company.query.filter(Company.code == code, Company.id != (c.id if c else 0)).first():
            flash("Ce code société existe déjà.", "danger")
        else:
            is_new = c is None
            if is_new:
                c = Company()
                db.session.add(c)
            _fill_company(c, request.form)
            c.code = code
            c.active = form_bool(request.form, "active") if not is_new else True
            db.session.flush()
            audit("company.create" if is_new else "company.update", c, {"nom": c.name}, company_id=c.id)
            db.session.commit()
            flash("Société enregistrée.", "success")
            return redirect(url_for("company.companies"))
    return render_template("company/form.html", c=c, currencies=_currencies())


def _currencies():
    return Currency.query.filter_by(active=True).order_by(Currency.code).all()


# ---------------------------------------------------------------------------
# Paramétrage de la société courante
# ---------------------------------------------------------------------------
@bp.route("/parametres", methods=["GET", "POST"])
@permission_required("company.settings")
def settings():
    c = g.company
    if request.method == "POST":
        _fill_company(c, request.form)
        audit("company.settings", c, {k: v for k, v in request.form.items() if k != "csrf_token"})
        db.session.commit()
        flash("Paramètres de la société enregistrés.", "success")
        return redirect(url_for("company.settings"))
    return render_template(
        "company/settings.html", c=c, currencies=_currencies(),
        domains=Domain.query.filter_by(active=True).order_by(Domain.name).all(),
        rates=sorted(c.rates, key=lambda r: (r.from_currency.code, r.to_currency.code, r.valid_from), reverse=False),
        bce=_bce_info(),
    )


def _bce_info():
    from .. import ecb

    day, rates = ecb.last_publication()
    main = ["USD", "GBP", "CNY", "JPY", "CHF"]
    return {"date": day, "rates": sorted([r for r in rates if r.quote in main], key=lambda r: main.index(r.quote)),
            "count": len(rates), "fetched_at": max((r.fetched_at for r in rates), default=None),
            "state": ecb.state, "minutes": current_app.config.get("ECB_SYNC_MINUTES")}


@bp.route("/parametres/bce", methods=["POST"])
@permission_required("company.settings")
def sync_ecb():
    from ..ecb import ECBError, sync

    try:
        day, n = sync()
    except ECBError as e:
        flash(str(e), "danger")
    else:
        audit("bce.sync", None, {"date": day.isoformat(), "taux": n})
        db.session.commit()
        flash(f"Taux de référence BCE du {day:%d/%m/%Y} récupérés"
              + (f" ({n} nouveau(x))." if n else " : déjà à jour."), "success")
    return redirect(url_for("company.settings") + "#bce")


@bp.route("/parametres/taux", methods=["POST"])
@permission_required("company.settings")
def add_rate():
    c = g.company
    try:
        f = int(request.form["from_currency_id"])
        t = int(request.form["to_currency_id"])
        rate = float(request.form["rate"].replace(",", ".").replace(" ", ""))
        valid = datetime.strptime(request.form.get("valid_from") or date.today().isoformat(), "%Y-%m-%d").date()
    except (KeyError, ValueError):
        flash("Taux de change invalide.", "danger")
        return redirect(url_for("company.settings") + "#taux")
    if f == t or rate <= 0:
        flash("Choisissez deux devises différentes et un taux positif.", "danger")
        return redirect(url_for("company.settings") + "#taux")
    r = ExchangeRate(company=c, from_currency_id=f, to_currency_id=t, rate=rate, valid_from=valid)
    db.session.add(r)
    audit("rate.create", r, {"de": f, "vers": t, "taux": rate})
    db.session.commit()
    flash("Taux de change ajouté.", "success")
    return redirect(url_for("company.settings") + "#taux")


@bp.route("/parametres/taux/<int:rate_id>/supprimer", methods=["POST"])
@permission_required("company.settings")
def delete_rate(rate_id):
    r = db.session.get(ExchangeRate, rate_id)
    if r is None or r.company_id != g.company.id:
        abort(404)
    db.session.delete(r)
    audit("rate.delete", r)
    db.session.commit()
    flash("Taux supprimé.", "success")
    return redirect(url_for("company.settings") + "#taux")


# ---------------------------------------------------------------------------
# Devises (référentiel commun)
# ---------------------------------------------------------------------------
@bp.route("/devises", methods=["GET", "POST"])
@login_required
def currencies():
    if request.method == "POST":
        if not current_user.is_admin:
            abort(403)
        cid = request.form.get("id")
        code = request.form.get("code", "").strip().upper()
        if len(code) != 3:
            flash("Le code devise doit comporter 3 lettres (ISO 4217).", "danger")
            return redirect(url_for("company.currencies"))
        cur = db.session.get(Currency, int(cid)) if cid else Currency.query.filter_by(code=code).first()
        if cur is None:
            cur = Currency(code=code)
            db.session.add(cur)
        cur.code = code
        cur.name = request.form.get("name", "").strip() or code
        cur.symbol = request.form.get("symbol", "").strip()
        cur.decimals = int(request.form.get("decimals") or 2)
        cur.active = form_bool(request.form, "active")
        audit("currency.save", cur, {"code": code})
        db.session.commit()
        flash("Devise enregistrée.", "success")
        return redirect(url_for("company.currencies"))
    return render_template("company/currencies.html", currencies=Currency.query.order_by(Currency.code).all())
