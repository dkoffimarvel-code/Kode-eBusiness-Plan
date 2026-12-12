from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from ..extensions import db
from ..models import PERMISSION_CODES, PERMISSIONS, Company, Role, User, UserCompanyAccess
from ..services import audit
from . import admin_required, form_bool

bp = Blueprint("admin", __name__)


def _can_manage_users():
    return current_user.is_admin or (g.company is not None and "users.manage" in g.perms)


def _managed_companies():
    if current_user.is_admin:
        return Company.query.order_by(Company.name).all()
    return [g.company] if g.company is not None else []


@bp.route("/utilisateurs")
@login_required
def users():
    if not _can_manage_users():
        abort(403)
    if current_user.is_admin:
        users = User.query.order_by(User.username).all()
    else:
        users = (User.query.join(UserCompanyAccess).filter(UserCompanyAccess.company_id == g.company.id)
                 .order_by(User.username).all())
    return render_template("admin/users.html", users=users)


@bp.route("/utilisateurs/nouveau", methods=["GET", "POST"])
@bp.route("/utilisateurs/<int:user_id>", methods=["GET", "POST"])
@login_required
def user_form(user_id=None):
    if not _can_manage_users():
        abort(403)
    u = db.session.get(User, user_id) if user_id else None
    if user_id and u is None:
        abort(404)
    if u is not None and u.is_admin and not current_user.is_admin:
        abort(403)
    if u is not None and not current_user.is_admin and u.access_for(g.company.id) is None:
        abort(404)
    companies = _managed_companies()
    if request.method == "POST":
        f = request.form
        username = f.get("username", "").strip()
        if not username:
            flash("L'identifiant est obligatoire.", "danger")
            return redirect(request.url)
        if User.query.filter(User.username == username, User.id != (u.id if u else 0)).first():
            flash("Cet identifiant est déjà utilisé.", "danger")
            return redirect(request.url)
        pw = f.get("password", "")
        if u is None and len(pw) < 6:
            flash("Saisissez un mot de passe d'au moins 6 caractères.", "danger")
            return redirect(request.url)
        is_new = u is None
        if is_new:
            u = User(username=username)
            db.session.add(u)
        u.username = username
        u.full_name = f.get("full_name", "").strip() or None
        u.email = f.get("email", "").strip() or None
        if pw:
            if len(pw) < 6:
                flash("Le mot de passe doit contenir au moins 6 caractères.", "danger")
                return redirect(request.url)
            u.set_password(pw)
        if current_user.is_admin:
            want_admin = form_bool(f, "is_admin")
            want_active = form_bool(f, "active") if not is_new else True
            if u.id == current_user.id and (not want_admin or not want_active):
                flash("Vous ne pouvez pas retirer vos propres droits d'administrateur ni désactiver votre compte.",
                      "warning")
            else:
                u.is_admin = want_admin
                u.active = want_active
        elif not is_new and u.id != current_user.id:
            u.active = form_bool(f, "active")
        db.session.flush()
        # Accès par société
        for c in companies:
            role_id = f.get(f"role_{c.id}")
            access = u.access_for(c.id)
            if not role_id:
                if access is not None:
                    db.session.delete(access)
                    u.accesses.remove(access)
                continue
            if access is None:
                access = UserCompanyAccess(user=u, company=c)
                db.session.add(access)
            access.role_id = int(role_id)
            access.extra_permissions = [p for p in f.getlist(f"extra_{c.id}") if p in PERMISSION_CODES]
            access.denied_permissions = [p for p in f.getlist(f"deny_{c.id}") if p in PERMISSION_CODES]
        if f.get("default_company_id"):
            u.default_company_id = int(f["default_company_id"])
        audit("user.create" if is_new else "user.update", u, {"identifiant": u.username})
        db.session.commit()
        flash("Utilisateur enregistré.", "success")
        return redirect(url_for("admin.users"))
    return render_template(
        "admin/user_form.html", u=u, companies=companies, roles=Role.query.order_by(Role.name).all(),
        permissions=PERMISSIONS,
    )


@bp.route("/roles")
@admin_required
def roles():
    return render_template("admin/roles.html", roles=Role.query.order_by(Role.name).all(), permissions=PERMISSIONS)


@bp.route("/roles/nouveau", methods=["GET", "POST"])
@bp.route("/roles/<int:role_id>", methods=["GET", "POST"])
@admin_required
def role_form(role_id=None):
    r = db.session.get(Role, role_id) if role_id else None
    if role_id and r is None:
        abort(404)
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        if not name:
            flash("Le nom du rôle est obligatoire.", "danger")
            return redirect(request.url)
        if Role.query.filter(Role.name == name, Role.id != (r.id if r else 0)).first():
            flash("Ce rôle existe déjà.", "danger")
            return redirect(request.url)
        if r is None:
            r = Role(name=name)
            db.session.add(r)
        r.name = name
        r.description = request.form.get("description", "").strip() or None
        r.permissions = [p for p in request.form.getlist("permissions") if p in PERMISSION_CODES]
        db.session.flush()
        audit("role.save", r, {"nom": r.name, "droits": sorted(r.permissions)})
        db.session.commit()
        flash("Rôle enregistré.", "success")
        return redirect(url_for("admin.roles"))
    return render_template("admin/role_form.html", r=r, permissions=PERMISSIONS)


@bp.route("/roles/<int:role_id>/supprimer", methods=["POST"])
@admin_required
def role_delete(role_id):
    r = db.session.get(Role, role_id) or abort(404)
    if UserCompanyAccess.query.filter_by(role_id=r.id).count():
        flash("Ce rôle est attribué à des utilisateurs : retirez-le d'abord.", "danger")
    else:
        db.session.delete(r)
        audit("role.delete", r, {"nom": r.name})
        db.session.commit()
        flash("Rôle supprimé.", "success")
    return redirect(url_for("admin.roles"))
