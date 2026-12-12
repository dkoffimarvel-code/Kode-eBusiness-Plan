from flask import Blueprint, abort, g, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required

from ..models import AuditLog, BusinessPlan, Client

bp = Blueprint("main", __name__)


@bp.route("/")
@login_required
def index():
    stats, recent = {}, []
    if g.company is not None:
        clients_q = Client.query.filter_by(company_id=g.company.id)
        bps_q = BusinessPlan.query.join(Client).filter(Client.company_id == g.company.id)
        stats = {
            "clients": clients_q.count(),
            "bps": bps_q.count(),
            "valides": bps_q.filter(BusinessPlan.status == "valide").count(),
            "brouillons": bps_q.filter(BusinessPlan.status == "brouillon").count(),
        }
        if "bp.view" in g.perms:
            recent = bps_q.order_by(BusinessPlan.updated_at.desc()).limit(10).all()
    return render_template("main/index.html", stats=stats, recent=recent)


@bp.route("/societe/<int:company_id>/activer")
@login_required
def switch_company(company_id):
    if not any(c.id == company_id for c in current_user.companies()):
        abort(403)
    session["company_id"] = company_id
    return redirect(request.referrer if request.referrer and "/bp/" not in request.referrer
                    and "/clients/" not in request.referrer else url_for("main.index"))


@bp.route("/journal")
@login_required
def journal():
    q = AuditLog.query
    if not current_user.is_admin:
        if g.company is None or "users.manage" not in g.perms:
            abort(403)
        q = q.filter_by(company_id=g.company.id)
    logs = q.order_by(AuditLog.at.desc()).limit(500).all()
    return render_template("main/journal.html", logs=logs)
