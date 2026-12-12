"""Assistant IA d'un business plan : questions, analyse des chiffres et des risques, aide à la rédaction."""
import re

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from flask_login import current_user
from markupsafe import Markup

from .. import ai
from ..document import build, join_sections, split_sections
from ..document.html import HtmlRenderer
from ..extensions import db
from ..models import AIMessage
from ..services import _document_inputs, audit, compute, document_text
from . import permission_required
from .bps import _currencies, _get, render_document_edit

bp = Blueprint("assistant", __name__)

ANALYSIS_TITLE = "Analyse de l'assistant IA"


def _render_answers(b, messages) -> dict:
    """Réponses de l'assistant mises en forme (titres, listes, tableaux et valeurs liées du modèle)."""
    out = {}
    answers = [m for m in messages if m.role == "assistant"]
    if not answers:
        return out
    values, ctx, evaluate = _document_inputs(b)
    for m in answers:
        try:
            doc, r = build(m.content, values, ctx, evaluate)
            out[m.id] = Markup(HtmlRenderer(doc, r).fragment())
        except Exception:  # texte libre inattendu : affiché tel quel
            out[m.id] = None
    return out


@bp.route("/bp/<int:bp_id>/assistant", methods=["GET", "POST"])
@permission_required("ai.use")
def assistant(bp_id):
    b = _get(bp_id)
    if request.method == "POST":
        action = request.form.get("action", "question")
        if action == "effacer":
            if "bp.edit" not in g.perms:
                abort(403)
            AIMessage.query.filter_by(bp_id=b.id).delete()
            audit("ai.clear", b)
            db.session.commit()
            flash("Historique de l'assistant effacé.", "success")
            return redirect(url_for("assistant.assistant", bp_id=b.id))
        if action == "analyse":
            question, kind = "Analyse les chiffres et les risques de ce business plan.", "analyse"
        else:
            question, kind = (request.form.get("question") or "").strip(), "question"
            if not question:
                flash("Saisissez une question.", "warning")
                return redirect(url_for("assistant.assistant", bp_id=b.id))
        history = [(m.role, m.content) for m in b.ai_messages if m.kind == "question"]
        try:
            answer = ai.analyse(b) if kind == "analyse" else ai.chat(b, history, question)
        except ai.AIError as e:
            flash(str(e), "danger")
            return render_template("bps/assistant.html", **_page(b, question=question if kind == "question" else ""))
        db.session.add(AIMessage(bp=b, user_id=current_user.id, role="user", kind=kind, content=question))
        db.session.add(AIMessage(bp=b, user_id=current_user.id, role="assistant", kind=kind, content=answer))
        audit("ai." + kind, b, {"modele": ai.model_name()})
        db.session.commit()
        return redirect(url_for("assistant.assistant", bp_id=b.id, _anchor="fin"))
    return render_template("bps/assistant.html", **_page(b))


def _page(b, question=""):
    model, _, _ = compute(b)
    messages = list(b.ai_messages)
    return dict(b=b, model=model, messages=messages, answers=_render_answers(b, messages), question=question,
                enabled=ai.is_enabled(), model_name=ai.model_name(), currencies=_currencies(),
                editable="bp.edit" in g.perms and not b.is_locked)


@bp.route("/bp/<int:bp_id>/assistant/<int:msg_id>/document", methods=["POST"])
@permission_required("bp.edit")
def to_document(bp_id, msg_id):
    """Insère une réponse de l'assistant comme chapitre du document (avant l'annexe s'il y en a une)."""
    b = _get(bp_id)
    m = AIMessage.query.filter_by(id=msg_id, bp_id=b.id, role="assistant").first() or abort(404)
    if b.is_locked:
        flash("Business plan verrouillé : le document ne peut plus être modifié.", "danger")
        return redirect(url_for("assistant.assistant", bp_id=b.id))
    pre, sections = split_sections(document_text(b))
    title = request.form.get("titre", "").strip() or ANALYSIS_TITLE
    pos = next((i for i, (t, _) in enumerate(sections) if t.lower().startswith("annexe")), len(sections))
    body = re.sub(r"^# ", "## ", m.content, flags=re.M)  # pas de nouveau chapitre caché dans la réponse
    sections.insert(pos, (title, body))
    b.document_md = join_sections(pre, sections)
    audit("ai.to_document", b, {"chapitre": title})
    db.session.commit()
    flash(f"Chapitre « {title} » ajouté au document : relisez-le avant de l'exporter.", "success")
    return redirect(url_for("bps.document_edit", bp_id=b.id, partie=pos))


@bp.route("/bp/<int:bp_id>/document/ia", methods=["POST"])
@permission_required("ai.use")
def rewrite(bp_id):
    """Proposition de l'assistant pour le chapitre ouvert dans l'éditeur ; rien n'est enregistré."""
    b = _get(bp_id)
    if "bp.edit" not in g.perms or b.is_locked:
        abort(403)
    part = request.form.get("partie", "tout")
    content = (request.form.get("contenu") or "").replace("\r\n", "\n")
    title = request.form.get("titre") or None
    instruction = request.form.get("consigne", "")
    try:
        proposal = ai.rewrite_section(b, title or "", content, instruction)
    except ai.AIError as e:
        flash(str(e), "danger")
        return render_document_edit(b, part, content=content, title=title, instruction=instruction)
    audit("ai.rewrite", b, {"partie": part, "modele": ai.model_name()})
    db.session.commit()
    flash("Proposition de l'assistant IA : relisez-la, modifiez-la si besoin, puis enregistrez "
          "(ou rechargez le chapitre pour l'abandonner).", "info")
    return render_document_edit(b, part, content=proposal, title=title, proposal=True, instruction=instruction)
