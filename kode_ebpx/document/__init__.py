"""Documents de business plan : rédaction, aperçu et exports PDF / Word."""
from __future__ import annotations

from .html import render_html
from .markup import Document, parse, split_sections, join_sections  # noqa: F401
from .resolve import Resolver


def watermark_for(meta: dict, status: str | None) -> str:
    w = (meta.get("filigrane") or "auto").strip()
    if w.lower() in ("aucun", "non", "none", ""):
        return ""
    if w.lower() == "auto":
        return "DRAFT" if status in (None, "brouillon", "en_revue") else ""
    return w


def build(text: str, values: dict, context: dict | None = None, evaluate=None):
    doc = parse(text)
    r = Resolver(values, context, evaluate)
    r.set_scenarios(doc.blocks)
    return doc, r


def to_html(text: str, values: dict, context: dict | None = None, screen=False, evaluate=None) -> str:
    doc, r = build(text, values, context, evaluate)
    return render_html(doc, r, screen=screen)


def to_docx(text: str, values: dict, context: dict | None = None, evaluate=None) -> bytes:
    from .docx_out import render_docx

    doc, r = build(text, values, context, evaluate)
    return render_docx(doc, r)


def to_pdf(text: str, values: dict, context: dict | None = None, status: str | None = None, evaluate=None) -> bytes:
    from .pdf import PdfError, decorate, docx_to_pdf, find_browser, html_to_pdf

    doc, r = build(text, values, context, evaluate)
    footer = r.text(doc.meta.get("pied", ""))
    if find_browser():
        raw = html_to_pdf(render_html(doc, r))
    else:
        from .docx_out import render_docx

        raw = docx_to_pdf(render_docx(doc, r))
        footer = None  # le pied de page Word est déjà numéroté
    try:
        return decorate(raw, footer if footer is not None else None, watermark_for(doc.meta, status))
    except Exception as e:  # pragma: no cover
        raise PdfError(f"Mise en page du PDF impossible ({e}).") from e
