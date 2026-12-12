
from flask import Blueprint, flash, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required, login_user, logout_user

from ..extensions import db
from ..models import User, utcnow
from ..services import audit

bp = Blueprint("auth", __name__)


@bp.route("/connexion", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("main.index"))
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        user = User.query.filter_by(username=username).first()
        if user and user.active and user.check_password(request.form.get("password", "")):
            login_user(user, remember=bool(request.form.get("remember")))
            user.last_login_at = utcnow()
            session.pop("company_id", None)
            audit("auth.login", user, company_id=None)
            db.session.commit()
            nxt = request.args.get("next")
            if nxt and nxt.startswith("/") and not nxt.startswith("//"):
                return redirect(nxt)
            return redirect(url_for("main.index"))
        flash("Identifiant ou mot de passe incorrect.", "danger")
    return render_template("auth/login.html")


@bp.route("/deconnexion")
def logout():
    logout_user()
    session.clear()
    return redirect(url_for("auth.login"))


@bp.route("/profil", methods=["GET", "POST"])
@login_required
def profile():
    if request.method == "POST":
        u = current_user
        if not u.check_password(request.form.get("current_password", "")):
            flash("Mot de passe actuel incorrect.", "danger")
            return redirect(url_for("auth.profile"))
        new_username = request.form.get("username", "").strip()
        if new_username and new_username != u.username:
            if User.query.filter(User.username == new_username, User.id != u.id).first():
                flash("Cet identifiant est déjà utilisé.", "danger")
                return redirect(url_for("auth.profile"))
            u.username = new_username
        u.full_name = request.form.get("full_name", "").strip() or u.full_name
        u.email = request.form.get("email", "").strip() or None
        pw, pw2 = request.form.get("new_password", ""), request.form.get("new_password2", "")
        if pw:
            if pw != pw2:
                flash("Les deux nouveaux mots de passe ne correspondent pas.", "danger")
                return redirect(url_for("auth.profile"))
            if len(pw) < 6:
                flash("Le mot de passe doit contenir au moins 6 caractères.", "danger")
                return redirect(url_for("auth.profile"))
            u.set_password(pw)
        audit("user.profile", u)
        db.session.commit()
        flash("Profil mis à jour.", "success")
        return redirect(url_for("auth.profile"))
    return render_template("auth/profile.html")
