"""ERP Kode eBPx — business plans multi-sociétés, multi-devises, par domaine d'activité."""
from __future__ import annotations

import os

import click
from flask import Flask, g, session
from flask_login import current_user

from .config import Config
from .extensions import csrf, db, login_manager

__version__ = "1.0.0"


def create_app(config_object=Config):
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_object(config_object)
    app.config.setdefault("MAX_FORM_PARTS", 20000)
    os.makedirs(app.instance_path, exist_ok=True)

    db.init_app(app)
    csrf.init_app(app)
    login_manager.init_app(app)
    login_manager.login_view = "auth.login"
    login_manager.login_message = "Veuillez vous connecter pour accéder à l'ERP."
    login_manager.login_message_category = "warning"

    from . import models  # noqa: F401
    from .models import Company, User

    @login_manager.user_loader
    def load_user(user_id):
        return db.session.get(User, int(user_id))

    from .views import register_blueprints

    register_blueprints(app)

    @app.before_request
    def load_company():
        g.company = None
        if not current_user.is_authenticated:
            return
        companies = current_user.companies()
        cid = session.get("company_id") or current_user.default_company_id
        company = next((c for c in companies if c.id == cid), None)
        if company is None and companies:
            company = companies[0]
        if company is not None:
            session["company_id"] = company.id
        g.company = company
        g.companies = companies
        g.perms = current_user.permissions_for(company.id) if company else set()

    from flask import render_template

    @app.errorhandler(403)
    def forbidden(e):
        return render_template("error.html", code=403, message="Vous n'avez pas les droits nécessaires pour cette action."), 403

    @app.errorhandler(404)
    def not_found(e):
        return render_template("error.html", code=404, message="Page ou élément introuvable."), 404

    @app.context_processor
    def inject():
        def can(perm):
            return perm in getattr(g, "perms", set())

        from . import ai

        return {"can": can, "app_version": __version__, "ai_enabled": ai.is_enabled}

    from .engine.workbook import format_value

    app.jinja_env.filters["fmt"] = format_value
    app.jinja_env.filters["dt"] = lambda d: d.strftime("%d/%m/%Y %H:%M") if d else ""
    app.jinja_env.filters["d"] = lambda d: d.strftime("%d/%m/%Y") if d else ""

    @app.cli.command("init-db")
    def init_db_cmd():
        """Crée les tables et les données de référence (admin/admin1234)."""
        from .seed import init_database

        loaded = init_database()
        click.echo("Base initialisée." + (f" Modèles chargés : {', '.join(loaded)}" if loaded else ""))

    @app.cli.command("sync-bce")
    def sync_bce_cmd():
        """Récupère les derniers taux de référence publiés par la BCE."""
        from .ecb import ECBError, sync

        try:
            day, n = sync()
        except ECBError as e:
            raise click.ClickException(str(e)) from None
        click.echo(f"Taux BCE du {day:%d/%m/%Y} : {n} taux nouveau(x) ou modifié(s).")

    @app.before_request
    def _start_bce_sync():
        from .ecb import start_background_sync

        start_background_sync(app)

    @app.cli.command("reset-admin")
    @click.option("--username", default=None)
    @click.option("--password", default=None)
    def reset_admin(username, password):
        """Réinitialise le compte administrateur (par défaut admin / admin1234)."""
        u = User.query.filter_by(is_admin=True).order_by(User.id).first()
        if u is None:
            u = User(is_admin=True, full_name="Administrateur")
            db.session.add(u)
        u.username = username or app.config["ADMIN_USERNAME"]
        u.set_password(password or app.config["ADMIN_PASSWORD"])
        u.active = True
        db.session.commit()
        click.echo(f"Administrateur : {u.username}")

    with app.app_context():
        if not app.config.get("TESTING"):
            from sqlalchemy.exc import OperationalError

            from .seed import init_database

            try:
                init_database()
            except OperationalError as e:
                url = db.engine.url.render_as_string(hide_password=True)
                raise SystemExit(
                    "\nImpossible de se connecter à la base de données :\n"
                    f"    {url}\n"
                    "Vérifiez que le service PostgreSQL est démarré, que la base et l'utilisateur existent\n"
                    "(voir docs/INSTALLATION_WINDOWS.md) et les paramètres du fichier config.env.\n"
                    f"Détail : {str(e.orig).strip()}\n"
                ) from None
    _ = Company
    return app
