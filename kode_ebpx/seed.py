"""Initialisation de la base : devises, rôles, administrateur, société, domaines."""
from __future__ import annotations

from pathlib import Path

from flask import current_app

from . import presets
from .extensions import db
from .models import PERMISSION_CODES, Company, Currency, Domain, ExchangeRate, Role, User
from .services import DEFAULT_CURRENCIES, add_template

DEFAULT_ROLES = {
    "Administrateur société": ("Tous les droits sur la société", PERMISSION_CODES),
    "Analyste financier": (
        "Clients et business plans : création, saisie, export",
        ["clients.view", "clients.edit", "bp.view", "bp.edit", "bp.export", "ai.use"],
    ),
    "Validateur": (
        "Consultation, validation et export des business plans",
        ["clients.view", "bp.view", "bp.validate", "bp.export"],
    ),
    "Lecteur": ("Consultation seule", ["clients.view", "bp.view"]),
}


def seed_reference_data():
    for code, name, symbol, dec in DEFAULT_CURRENCIES:
        if not Currency.query.filter_by(code=code).first():
            db.session.add(Currency(code=code, name=name, symbol=symbol, decimals=dec))
    db.session.flush()
    for name, (desc, perms) in DEFAULT_ROLES.items():
        if not Role.query.filter_by(name=name).first():
            r = Role(name=name, description=desc)
            r.permissions = perms
            db.session.add(r)
    db.session.flush()


def seed_admin():
    if User.query.filter_by(is_admin=True).first():
        return None
    cfg = current_app.config
    admin = User(username=cfg["ADMIN_USERNAME"], full_name="Administrateur", is_admin=True)
    admin.set_password(cfg["ADMIN_PASSWORD"])
    db.session.add(admin)
    return admin


def seed_company():
    if Company.query.first():
        return None
    xof = Currency.query.filter_by(code="XOF").one()
    c = Company(code="KODE", name="Kode", base_currency=xof, amount_unit=1000, country="Côte d'Ivoire")
    db.session.add(c)
    db.session.flush()
    eur = Currency.query.filter_by(code="EUR").one()
    usd = Currency.query.filter_by(code="USD").one()
    # Parité fixe FCFA/EUR ; USD indicatif, à mettre à jour dans le paramétrage de la société
    db.session.add(ExchangeRate(company=c, from_currency=eur, to_currency=xof, rate=655.957))
    db.session.add(ExchangeRate(company=c, from_currency=usd, to_currency=xof, rate=round(655.957 / 1.09, 3)))
    return c


def seed_domains():
    """Crée les domaines prédéfinis et charge leurs modèles quand ils sont disponibles."""
    loaded = []
    gen = Domain.query.filter_by(code=presets.GENERIQUE["code"]).first()
    if gen is None:
        gen = Domain(code=presets.GENERIQUE["code"], name=presets.GENERIQUE["name"],
                     description=presets.GENERIQUE["description"])
        db.session.add(gen)
        db.session.flush()
    if not gen.templates:
        add_template(gen, presets.GENERIQUE["template_name"], "modele_generique.xlsx",
                     presets.build_generic_workbook(), presets.GENERIQUE["config"],
                     presets.GENERIQUE["currency_code"], presets.GENERIQUE["amount_unit"])
        loaded.append(gen.name)

    p = presets.CAOUTCHOUC
    dom = Domain.query.filter_by(code=p["code"]).first()
    if dom is None:
        dom = Domain(code=p["code"], name=p["name"], description=p["description"])
        db.session.add(dom)
        db.session.flush()
    if not dom.templates:
        path = Path(current_app.config["MODELES_DIR"]) / p["file"]
        if path.is_file():
            add_template(dom, p["template_name"], p["file"], path.read_bytes(), p["config"],
                         p["currency_code"], p["amount_unit"])
            loaded.append(dom.name)
    _link_eurusd(dom)
    _seed_documents(gen, presets.GENERIC_DOCUMENT)
    doc_path = Path(current_app.config["MODELES_DIR"]) / p["document_file"]
    if doc_path.is_file():
        _seed_documents(dom, doc_path.read_text(encoding="utf-8"))
    return loaded


def _seed_documents(dom, text: str):
    """Modèle de document rédigé des modèles du domaine qui n'en ont pas encore."""
    for t in dom.templates:
        if not t.document_md:
            t.document_md = text


def _link_eurusd(dom):
    """Bases existantes : relie la parité EUR/USD des modèles caoutchouc au taux BCE."""
    from .services import template_model

    for t in dom.templates:
        cfg = t.config
        if "market_links" in cfg:
            continue  # déjà paramétré (ou délié volontairement : liste vide)
        try:
            cell = template_model(t).cells.get(("Hypothèses", "A10"))
        except Exception:
            continue
        if cell is not None and isinstance(cell.value, str) and "EUR/USD" in cell.value:
            cfg["market_links"] = [presets.MARKET_LINK_EURUSD]
            t.config = cfg


def upgrade_schema():
    """Mises à niveau légères d'une base existante (colonnes ajoutées entre versions)."""
    from sqlalchemy import inspect, text

    insp = inspect(db.engine)
    if "bp_template" in insp.get_table_names():
        cols = {c["name"] for c in insp.get_columns("bp_template")}
        if "revision" not in cols:
            db.session.execute(text("ALTER TABLE bp_template ADD COLUMN revision INTEGER NOT NULL DEFAULT 1"))
            db.session.commit()
        if "document_md" not in cols:
            db.session.execute(text("ALTER TABLE bp_template ADD COLUMN document_md TEXT"))
            db.session.commit()
    if "business_plan" in insp.get_table_names():
        cols = {c["name"] for c in insp.get_columns("business_plan")}
        if "structure_json" not in cols:
            db.session.execute(text("ALTER TABLE business_plan ADD COLUMN structure_json TEXT"))
            db.session.commit()
        if "document_md" not in cols:
            db.session.execute(text("ALTER TABLE business_plan ADD COLUMN document_md TEXT"))
            db.session.commit()


def _grant_new_permission(code: str, role_names):
    """Base existante : ajoute une permission apparue dans une nouvelle version aux rôles par défaut."""
    for r in Role.query.filter(Role.name.in_(role_names)).all():
        perms = r.permissions
        if code not in perms:
            r.permissions = perms | {code}
    db.session.flush()


def convert_templates():
    """Convertit en onglets/cellules stockés en base les modèles importés sous forme de fichier."""
    from .models import BPTemplate
    from .services import load_definition

    for t in BPTemplate.query.all():
        if not t.sheets:
            load_definition(t)


def init_database():
    from sqlalchemy import inspect

    tables = set(inspect(db.engine).get_table_names())
    db.create_all()
    upgrade_schema()
    seed_reference_data()
    if tables and "ai_message" not in tables:
        _grant_new_permission("ai.use", ("Administrateur société", "Analyste financier"))
    seed_admin()
    seed_company()
    loaded = seed_domains()
    db.session.commit()
    convert_templates()
    return loaded
