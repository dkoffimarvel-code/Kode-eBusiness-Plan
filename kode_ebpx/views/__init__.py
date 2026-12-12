from functools import wraps

from flask import abort, flash, g, redirect, url_for
from flask_login import current_user, login_required


def register_blueprints(app):
    from . import admin, assistant, auth, bps, clients, company, domains, main

    for mod in (auth, main, company, admin, domains, clients, bps, assistant):
        app.register_blueprint(mod.bp)


def permission_required(perm):
    """Exige une permission dans la société courante."""

    def deco(fn):
        @wraps(fn)
        @login_required
        def wrapper(*a, **kw):
            if g.company is None:
                flash("Aucune société ne vous est accessible. Contactez l'administrateur.", "danger")
                return redirect(url_for("main.index"))
            if perm not in g.perms:
                abort(403)
            return fn(*a, **kw)

        return wrapper

    return deco


def admin_required(fn):
    @wraps(fn)
    @login_required
    def wrapper(*a, **kw):
        if not current_user.is_admin:
            abort(403)
        return fn(*a, **kw)

    return wrapper


def check_company(obj_company_id):
    """Interdit l'accès à un objet d'une autre société que la société courante."""
    if g.company is None or obj_company_id != g.company.id:
        abort(404)


def form_bool(form, name):
    return form.get(name) in ("on", "1", "true", "oui")
