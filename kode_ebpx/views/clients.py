from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from flask_login import current_user

from ..extensions import db
from ..models import Client, Currency, Domain
from ..services import BusinessError, audit, compute, create_client, kpis
from . import check_company, permission_required

bp = Blueprint("clients", __name__)

FIELDS = ["name", "legal_form", "tax_id", "contact_name", "email", "phone", "address", "city", "country", "notes"]


def _domains():
    q = Domain.query.filter_by(active=True)
    allowed = g.company.allowed_domains
    if allowed:
        q = q.filter(Domain.id.in_([d.id for d in allowed]))
    return q.order_by(Domain.name).all()


@bp.route("/clients")
@permission_required("clients.view")
def clients():
    q = Client.query.filter_by(company_id=g.company.id)
    domain_id = request.args.get("domaine", type=int)
    search = request.args.get("q", "").strip()
    if domain_id:
        q = q.filter_by(domain_id=domain_id)
    if search:
        like = f"%{search}%"
        q = q.filter(db.or_(Client.name.ilike(like), Client.code.ilike(like), Client.city.ilike(like)))
    return render_template("clients/list.html", clients=q.order_by(Client.name).all(), domains=_domains(),
                           domain_id=domain_id, search=search)


@bp.route("/clients/nouveau", methods=["GET", "POST"])
@permission_required("clients.edit")
def client_new():
    domains = _domains()
    if request.method == "POST":
        f = request.form
        domain = db.session.get(Domain, f.get("domain_id", type=int) or 0)
        if not f.get("name", "").strip() or domain is None:
            flash("Le nom du client et le domaine d'activité sont obligatoires.", "danger")
        else:
            data = {k: (f.get(k, "").strip() or None) for k in FIELDS}
            data["currency_id"] = f.get("currency_id", type=int)
            data["code"] = f.get("code", "").strip()
            try:
                client = create_client(g.company, domain, f.get("bp_name", "").strip(), user=current_user, **data)
                db.session.commit()
            except BusinessError as e:
                db.session.rollback()
                flash(str(e), "danger")
            else:
                bp_ = client.business_plans[0]
                flash(f"Client « {client.name} » créé. Le business plan « {bp_.name} » a été généré "
                      f"à partir du modèle « {bp_.template} ».", "success")
                return redirect(url_for("bps.overview", bp_id=bp_.id))
    return render_template("clients/form.html", c=None, domains=domains,
                           currencies=Currency.query.filter_by(active=True).order_by(Currency.code).all())


@bp.route("/clients/<int:client_id>")
@permission_required("clients.view")
def client_view(client_id):
    c = db.session.get(Client, client_id) or abort(404)
    check_company(c.company_id)
    rows = []
    if "bp.view" in g.perms:
        for b in c.business_plans:
            try:
                _, values, _ = compute(b)
                rows.append((b, kpis(b, values)))
            except Exception:  # modèle illisible : on affiche quand même la ligne
                rows.append((b, []))
    return render_template("clients/view.html", c=c, rows=rows)


@bp.route("/clients/<int:client_id>/modifier", methods=["GET", "POST"])
@permission_required("clients.edit")
def client_edit(client_id):
    c = db.session.get(Client, client_id) or abort(404)
    check_company(c.company_id)
    if request.method == "POST":
        f = request.form
        if not f.get("name", "").strip():
            flash("Le nom du client est obligatoire.", "danger")
        else:
            for k in FIELDS:
                setattr(c, k, f.get(k, "").strip() or None)
            code = f.get("code", "").strip()
            if code and code != c.code:
                if Client.query.filter_by(company_id=c.company_id, code=code).first():
                    flash("Ce code client existe déjà.", "danger")
                    return redirect(request.url)
                c.code = code
            if f.get("currency_id", type=int):
                c.currency_id = f.get("currency_id", type=int)
            audit("client.update", c, {"nom": c.name})
            db.session.commit()
            flash("Client enregistré.", "success")
            return redirect(url_for("clients.client_view", client_id=c.id))
    return render_template("clients/form.html", c=c, domains=_domains(),
                           currencies=Currency.query.filter_by(active=True).order_by(Currency.code).all())


@bp.route("/clients/<int:client_id>/supprimer", methods=["POST"])
@permission_required("clients.delete")
def client_delete(client_id):
    c = db.session.get(Client, client_id) or abort(404)
    check_company(c.company_id)
    name = c.name
    audit("client.delete", c, {"nom": name, "business_plans": len(c.business_plans)})
    db.session.delete(c)
    db.session.commit()
    flash(f"Client « {name} » et ses business plans supprimés.", "success")
    return redirect(url_for("clients.clients"))
