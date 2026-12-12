"""Modèle de données de l'ERP Kode eBPx (SQLAlchemy)."""
from __future__ import annotations

import hashlib
import json
from datetime import date, datetime, timezone

from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from .extensions import db


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class TimestampMixin:
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow, nullable=False)


# ---------------------------------------------------------------------------
# Devises
# ---------------------------------------------------------------------------
class Currency(db.Model):
    __tablename__ = "currency"
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(3), unique=True, nullable=False)  # ISO 4217
    name = db.Column(db.String(80), nullable=False)
    symbol = db.Column(db.String(10), nullable=False, default="")
    decimals = db.Column(db.Integer, nullable=False, default=2)
    active = db.Column(db.Boolean, nullable=False, default=True)

    def __str__(self):
        return f"{self.code} – {self.name}"


class ExchangeRate(db.Model):
    """Taux de change propre à une société : 1 ``from`` = ``rate`` ``to``."""

    __tablename__ = "exchange_rate"
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("company.id", ondelete="CASCADE"), nullable=False)
    from_currency_id = db.Column(db.Integer, db.ForeignKey("currency.id"), nullable=False)
    to_currency_id = db.Column(db.Integer, db.ForeignKey("currency.id"), nullable=False)
    rate = db.Column(db.Float, nullable=False)
    valid_from = db.Column(db.Date, nullable=False, default=date.today)

    company = db.relationship("Company", back_populates="rates")
    from_currency = db.relationship("Currency", foreign_keys=[from_currency_id])
    to_currency = db.relationship("Currency", foreign_keys=[to_currency_id])


class MarketRate(db.Model):
    """Taux de référence publié par une source externe (BCE : 1 EUR = ``rate`` ``quote``)."""

    __tablename__ = "market_rate"
    __table_args__ = (db.UniqueConstraint("source", "quote", "rate_date"),)
    id = db.Column(db.Integer, primary_key=True)
    source = db.Column(db.String(10), nullable=False, default="BCE")
    base = db.Column(db.String(3), nullable=False, default="EUR")
    quote = db.Column(db.String(3), nullable=False)
    rate = db.Column(db.Float, nullable=False)
    rate_date = db.Column(db.Date, nullable=False)
    fetched_at = db.Column(db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc).replace(tzinfo=None))


# ---------------------------------------------------------------------------
# Sociétés et paramétrage
# ---------------------------------------------------------------------------
class Company(TimestampMixin, db.Model):
    __tablename__ = "company"
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(20), unique=True, nullable=False)
    name = db.Column(db.String(150), nullable=False)
    legal_form = db.Column(db.String(50))
    tax_id = db.Column(db.String(50))
    address = db.Column(db.String(255))
    city = db.Column(db.String(80))
    country = db.Column(db.String(80))
    phone = db.Column(db.String(40))
    email = db.Column(db.String(120))
    active = db.Column(db.Boolean, nullable=False, default=True)

    # Paramétrage propre à la société
    base_currency_id = db.Column(db.Integer, db.ForeignKey("currency.id"), nullable=False)
    amount_unit = db.Column(db.Integer, nullable=False, default=1000)  # 1, 1000, 1000000
    fiscal_year_start_month = db.Column(db.Integer, nullable=False, default=1)
    default_horizon_years = db.Column(db.Integer, nullable=False, default=6)
    client_code_prefix = db.Column(db.String(10), nullable=False, default="CLI")
    bp_status_on_create = db.Column(db.String(20), nullable=False, default="brouillon")
    export_include_cover = db.Column(db.Boolean, nullable=False, default=True)

    base_currency = db.relationship("Currency")
    rates = db.relationship("ExchangeRate", back_populates="company", cascade="all, delete-orphan")
    clients = db.relationship("Client", back_populates="company")
    allowed_domains = db.relationship("Domain", secondary="company_domain", lazy="subquery")

    def __str__(self):
        return self.name

    def convert(self, amount, from_code: str, to_code: str):
        """Convertit un montant avec les taux de la société (direct, inverse ou via la devise de base)."""
        if amount is None or from_code == to_code:
            return amount
        r = self.rate(from_code, to_code)
        return None if r is None else amount * r

    def rate(self, from_code: str, to_code: str):
        if from_code == to_code:
            return 1.0
        by_pair = {}
        for r in sorted(self.rates, key=lambda x: x.valid_from):
            by_pair[(r.from_currency.code, r.to_currency.code)] = r.rate
        if (from_code, to_code) in by_pair:
            return by_pair[(from_code, to_code)]
        if (to_code, from_code) in by_pair and by_pair[(to_code, from_code)]:
            return 1 / by_pair[(to_code, from_code)]
        base = self.base_currency.code
        if base not in (from_code, to_code):
            a = self.rate(from_code, base) if (from_code, base) in by_pair or (base, from_code) in by_pair else None
            b = self.rate(base, to_code) if (base, to_code) in by_pair or (to_code, base) in by_pair else None
            if a is not None and b is not None:
                return a * b
        return None


company_domain = db.Table(
    "company_domain",
    db.Column("company_id", db.Integer, db.ForeignKey("company.id", ondelete="CASCADE"), primary_key=True),
    db.Column("domain_id", db.Integer, db.ForeignKey("domain.id", ondelete="CASCADE"), primary_key=True),
)


# ---------------------------------------------------------------------------
# Utilisateurs et droits d'accès
# ---------------------------------------------------------------------------
PERMISSIONS = [
    ("clients.view", "Clients", "Consulter les clients"),
    ("clients.edit", "Clients", "Créer et modifier les clients"),
    ("clients.delete", "Clients", "Supprimer les clients"),
    ("bp.view", "Business plans", "Consulter les business plans"),
    ("bp.edit", "Business plans", "Créer et modifier les business plans (versions, hypothèses)"),
    ("bp.validate", "Business plans", "Valider / archiver un business plan"),
    ("bp.delete", "Business plans", "Supprimer un business plan"),
    ("bp.export", "Business plans", "Exporter en Excel"),
    ("ai.use", "Business plans", "Utiliser l'assistant IA (les données du business plan sont envoyées à Anthropic)"),
    ("domains.manage", "Paramétrage", "Gérer les domaines d'activité et leurs modèles"),
    ("company.settings", "Paramétrage", "Paramétrer la société (devises, taux, options)"),
    ("users.manage", "Administration", "Gérer les utilisateurs et leurs accès dans la société"),
]
PERMISSION_CODES = [p[0] for p in PERMISSIONS]


class Role(db.Model):
    __tablename__ = "role"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(60), unique=True, nullable=False)
    description = db.Column(db.String(255))
    permissions_json = db.Column(db.Text, nullable=False, default="[]")

    @property
    def permissions(self) -> set[str]:
        return set(json.loads(self.permissions_json or "[]"))

    @permissions.setter
    def permissions(self, value):
        self.permissions_json = json.dumps(sorted(set(value)))

    def __str__(self):
        return self.name


class User(UserMixin, TimestampMixin, db.Model):
    __tablename__ = "user"
    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(60), unique=True, nullable=False)
    full_name = db.Column(db.String(120))
    email = db.Column(db.String(120))
    password_hash = db.Column(db.String(255), nullable=False)
    is_admin = db.Column(db.Boolean, nullable=False, default=False)  # super-administrateur
    active = db.Column(db.Boolean, nullable=False, default=True)
    last_login_at = db.Column(db.DateTime)
    default_company_id = db.Column(db.Integer, db.ForeignKey("company.id", ondelete="SET NULL"))

    accesses = db.relationship("UserCompanyAccess", back_populates="user", cascade="all, delete-orphan")
    default_company = db.relationship("Company")

    def set_password(self, pw: str):
        self.password_hash = generate_password_hash(pw)

    def check_password(self, pw: str) -> bool:
        return check_password_hash(self.password_hash, pw)

    @property
    def is_active(self):
        return self.active

    def companies(self):
        if self.is_admin:
            return Company.query.filter_by(active=True).order_by(Company.name).all()
        return sorted({a.company for a in self.accesses if a.company.active}, key=lambda c: c.name)

    def access_for(self, company_id):
        for a in self.accesses:
            if a.company_id == company_id:
                return a
        return None

    def permissions_for(self, company_id) -> set[str]:
        if self.is_admin:
            return set(PERMISSION_CODES)
        a = self.access_for(company_id)
        if a is None:
            return set()
        perms = set(a.role.permissions) if a.role else set()
        perms |= a.extra_permissions
        perms -= a.denied_permissions
        return perms

    def can(self, perm: str, company_id) -> bool:
        return perm in self.permissions_for(company_id)

    def __str__(self):
        return self.full_name or self.username


class UserCompanyAccess(db.Model):
    """Accès d'un utilisateur à une société : rôle + ajustements fins."""

    __tablename__ = "user_company_access"
    __table_args__ = (db.UniqueConstraint("user_id", "company_id"),)
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False)
    company_id = db.Column(db.Integer, db.ForeignKey("company.id", ondelete="CASCADE"), nullable=False)
    role_id = db.Column(db.Integer, db.ForeignKey("role.id"), nullable=True)
    extra_json = db.Column(db.Text, nullable=False, default="[]")
    denied_json = db.Column(db.Text, nullable=False, default="[]")

    user = db.relationship("User", back_populates="accesses")
    company = db.relationship("Company")
    role = db.relationship("Role")

    @property
    def extra_permissions(self) -> set[str]:
        return set(json.loads(self.extra_json or "[]"))

    @extra_permissions.setter
    def extra_permissions(self, v):
        self.extra_json = json.dumps(sorted(set(v)))

    @property
    def denied_permissions(self) -> set[str]:
        return set(json.loads(self.denied_json or "[]"))

    @denied_permissions.setter
    def denied_permissions(self, v):
        self.denied_json = json.dumps(sorted(set(v)))


# ---------------------------------------------------------------------------
# Domaines d'activité et modèles de business plan
# ---------------------------------------------------------------------------
class Domain(TimestampMixin, db.Model):
    __tablename__ = "domain"
    id = db.Column(db.Integer, primary_key=True)
    code = db.Column(db.String(40), unique=True, nullable=False)
    name = db.Column(db.String(150), nullable=False)
    description = db.Column(db.Text)
    active = db.Column(db.Boolean, nullable=False, default=True)

    templates = db.relationship(
        "BPTemplate", back_populates="domain", cascade="all, delete-orphan", order_by="BPTemplate.version.desc()"
    )

    @property
    def active_template(self):
        for t in self.templates:
            if t.is_active:
                return t
        return None

    def __str__(self):
        return self.name


class BPTemplate(TimestampMixin, db.Model):
    """Modèle de business plan d'un domaine : un classeur Excel + sa configuration."""

    __tablename__ = "bp_template"
    id = db.Column(db.Integer, primary_key=True)
    domain_id = db.Column(db.Integer, db.ForeignKey("domain.id", ondelete="CASCADE"), nullable=False)
    name = db.Column(db.String(150), nullable=False)
    version = db.Column(db.Integer, nullable=False, default=1)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    # Classeur d'origine, conservé pour archive : le modèle de référence est en base
    # (onglets, lignes, cellules) et peut être modifié dans l'ERP.
    filename = db.Column(db.String(255), nullable=False)
    file_data = db.Column(db.LargeBinary, nullable=False)
    file_hash = db.Column(db.String(64), nullable=False)
    revision = db.Column(db.Integer, nullable=False, default=1, server_default="1")
    currency_code = db.Column(db.String(3), nullable=False, default="XOF")
    amount_unit = db.Column(db.Integer, nullable=False, default=1000)
    notes = db.Column(db.Text)
    # Configuration : indicateurs clés, séries pour graphiques, feuilles masquées...
    config_json = db.Column(db.Text, nullable=False, default="{}")
    # Modèle du document de business plan (texte rédigé, lié aux cellules du classeur)
    document_md = db.Column(db.Text)

    domain = db.relationship("Domain", back_populates="templates")
    sheets = db.relationship("TemplateSheet", back_populates="template", cascade="all, delete-orphan",
                             order_by="TemplateSheet.position", passive_deletes=True)

    @property
    def config(self) -> dict:
        try:
            return json.loads(self.config_json or "{}")
        except ValueError:
            return {}

    @config.setter
    def config(self, value):
        self.config_json = json.dumps(value, ensure_ascii=False, indent=2)

    def set_file(self, filename: str, data: bytes):
        self.filename = filename
        self.file_data = data
        self.file_hash = hashlib.sha256(data).hexdigest()

    @property
    def cache_key(self):
        return (self.id, self.revision)

    def __str__(self):
        return f"{self.name} (v{self.version})"


class TemplateSheet(db.Model):
    """Onglet d'un modèle de business plan."""

    __tablename__ = "template_sheet"
    __table_args__ = (db.UniqueConstraint("template_id", "name"),)
    id = db.Column(db.Integer, primary_key=True)
    template_id = db.Column(db.Integer, db.ForeignKey("bp_template.id", ondelete="CASCADE"), nullable=False, index=True)
    position = db.Column(db.Integer, nullable=False, default=0)
    name = db.Column(db.String(100), nullable=False)
    kind = db.Column(db.String(20), nullable=False, default="calcul")  # texte | saisie | calcul
    description = db.Column(db.Text)
    max_row = db.Column(db.Integer, nullable=False, default=1)
    max_col = db.Column(db.Integer, nullable=False, default=1)
    layout_json = db.Column(db.Text, nullable=False, default="{}")  # largeurs, fusions, volets figés
    roles_json = db.Column(db.Text, nullable=False, default="{}")  # n° de ligne -> rôle

    template = db.relationship("BPTemplate", back_populates="sheets")
    cells = db.relationship("TemplateCell", back_populates="sheet", cascade="all, delete-orphan", passive_deletes=True)

    @property
    def layout(self) -> dict:
        return json.loads(self.layout_json or "{}")

    @property
    def roles(self) -> dict:
        return {int(k): v for k, v in json.loads(self.roles_json or "{}").items()}

    @roles.setter
    def roles(self, value: dict):
        self.roles_json = json.dumps({str(k): v for k, v in sorted(value.items())})


class TemplateCell(db.Model):
    """Cellule d'un onglet de modèle : libellé, valeur par défaut ou formule, présentation."""

    __tablename__ = "template_cell"
    __table_args__ = (db.UniqueConstraint("sheet_id", "addr"),)
    id = db.Column(db.Integer, primary_key=True)
    sheet_id = db.Column(db.Integer, db.ForeignKey("template_sheet.id", ondelete="CASCADE"), nullable=False, index=True)
    addr = db.Column(db.String(12), nullable=False)
    row = db.Column(db.Integer, nullable=False)
    col = db.Column(db.Integer, nullable=False)
    num_value = db.Column(db.Float)
    text_value = db.Column(db.Text)
    formula = db.Column(db.Text)
    number_format = db.Column(db.String(80), nullable=False, default="General")
    is_input = db.Column(db.Boolean, nullable=False, default=False)
    critical = db.Column(db.Boolean, nullable=False, default=False)
    style_json = db.Column(db.Text, nullable=False, default="{}")  # gras, italique, couleurs, alignement

    sheet = db.relationship("TemplateSheet", back_populates="cells")


# ---------------------------------------------------------------------------
# Clients et business plans
# ---------------------------------------------------------------------------
class Client(TimestampMixin, db.Model):
    __tablename__ = "client"
    __table_args__ = (db.UniqueConstraint("company_id", "code"),)
    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("company.id", ondelete="CASCADE"), nullable=False)
    domain_id = db.Column(db.Integer, db.ForeignKey("domain.id"), nullable=False)
    code = db.Column(db.String(30), nullable=False)
    name = db.Column(db.String(150), nullable=False)
    legal_form = db.Column(db.String(50))
    tax_id = db.Column(db.String(50))
    contact_name = db.Column(db.String(120))
    email = db.Column(db.String(120))
    phone = db.Column(db.String(40))
    address = db.Column(db.String(255))
    city = db.Column(db.String(80))
    country = db.Column(db.String(80))
    currency_id = db.Column(db.Integer, db.ForeignKey("currency.id"), nullable=False)
    notes = db.Column(db.Text)
    created_by_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="SET NULL"))

    company = db.relationship("Company", back_populates="clients")
    domain = db.relationship("Domain")
    currency = db.relationship("Currency")
    created_by = db.relationship("User")
    business_plans = db.relationship(
        "BusinessPlan", back_populates="client", cascade="all, delete-orphan", order_by="BusinessPlan.created_at.desc()"
    )

    def __str__(self):
        return self.name


BP_STATUSES = {
    "brouillon": "Brouillon",
    "en_revue": "En revue",
    "valide": "Validé",
    "archive": "Archivé",
}


class BusinessPlan(TimestampMixin, db.Model):
    __tablename__ = "business_plan"
    id = db.Column(db.Integer, primary_key=True)
    client_id = db.Column(db.Integer, db.ForeignKey("client.id", ondelete="CASCADE"), nullable=False)
    template_id = db.Column(db.Integer, db.ForeignKey("bp_template.id"), nullable=False)
    parent_id = db.Column(db.Integer, db.ForeignKey("business_plan.id", ondelete="SET NULL"))
    name = db.Column(db.String(150), nullable=False)
    version = db.Column(db.Integer, nullable=False, default=1)
    status = db.Column(db.String(20), nullable=False, default="brouillon")
    currency_id = db.Column(db.Integer, db.ForeignKey("currency.id"), nullable=False)
    description = db.Column(db.Text)
    # Lignes ajoutées / supprimées dans les onglets (voir engine/structure.py)
    structure_json = db.Column(db.Text)
    # Document rédigé propre à ce business plan (vide : celui du modèle)
    document_md = db.Column(db.Text)
    created_by_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="SET NULL"))
    updated_by_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="SET NULL"))

    client = db.relationship("Client", back_populates="business_plans")
    template = db.relationship("BPTemplate")
    parent = db.relationship("BusinessPlan", remote_side=[id])
    currency = db.relationship("Currency")
    created_by = db.relationship("User", foreign_keys=[created_by_id])
    updated_by = db.relationship("User", foreign_keys=[updated_by_id])
    values = db.relationship("BPValue", back_populates="bp", cascade="all, delete-orphan")
    ai_messages = db.relationship("AIMessage", back_populates="bp", cascade="all, delete-orphan",
                                  order_by="AIMessage.id", passive_deletes=True)

    @property
    def company(self):
        return self.client.company

    @property
    def status_label(self):
        return BP_STATUSES.get(self.status, self.status)

    @property
    def is_locked(self):
        return self.status in ("valide", "archive")

    def overrides(self) -> dict:
        return {(v.sheet, v.cell): v.get() for v in self.values}

    @property
    def structure(self) -> list:
        return json.loads(self.structure_json) if self.structure_json else []

    @structure.setter
    def structure(self, ops: list):
        self.structure_json = json.dumps(ops, ensure_ascii=False) if ops else None

    def __str__(self):
        return f"{self.name} v{self.version}"


class BPValue(db.Model):
    """Valeur saisie dans un business plan (surcharge d'une cellule du modèle)."""

    __tablename__ = "bp_value"
    __table_args__ = (db.UniqueConstraint("bp_id", "sheet", "cell"),)
    id = db.Column(db.Integer, primary_key=True)
    bp_id = db.Column(db.Integer, db.ForeignKey("business_plan.id", ondelete="CASCADE"), nullable=False)
    sheet = db.Column(db.String(100), nullable=False)
    cell = db.Column(db.String(12), nullable=False)
    num_value = db.Column(db.Float)
    text_value = db.Column(db.Text)

    bp = db.relationship("BusinessPlan", back_populates="values")

    def get(self):
        if self.num_value is not None:
            v = self.num_value
            return int(v) if float(v).is_integer() and abs(v) < 1e15 else v
        return self.text_value

    def set(self, v):
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            self.num_value, self.text_value = float(v), None
        else:
            self.num_value, self.text_value = None, (None if v is None else str(v))


class AIMessage(db.Model):
    """Échange avec l'assistant IA au sujet d'un business plan."""

    __tablename__ = "ai_message"
    id = db.Column(db.Integer, primary_key=True)
    bp_id = db.Column(db.Integer, db.ForeignKey("business_plan.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="SET NULL"))
    role = db.Column(db.String(10), nullable=False)  # user | assistant
    kind = db.Column(db.String(20), nullable=False, default="question")  # question | analyse
    content = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow, nullable=False)

    bp = db.relationship("BusinessPlan", back_populates="ai_messages")
    user = db.relationship("User")


# ---------------------------------------------------------------------------
# Journal d'audit
# ---------------------------------------------------------------------------
class AuditLog(db.Model):
    __tablename__ = "audit_log"
    id = db.Column(db.Integer, primary_key=True)
    at = db.Column(db.DateTime, default=utcnow, nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="SET NULL"))
    company_id = db.Column(db.Integer, db.ForeignKey("company.id", ondelete="SET NULL"))
    action = db.Column(db.String(60), nullable=False)
    object_type = db.Column(db.String(40))
    object_id = db.Column(db.Integer)
    details = db.Column(db.Text)

    user = db.relationship("User")
    company = db.relationship("Company")
