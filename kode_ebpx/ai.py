"""Assistant IA : questions sur un business plan, analyse des chiffres et des risques, rédaction du document.

L'assistant s'appuie sur l'API Claude d'Anthropic (SDK officiel ``anthropic``). Les données du business plan
(valeurs calculées de chaque onglet, saisies, texte du document) sont envoyées à l'API à chaque demande.

Paramètres (``config.env``) :

* ``ANTHROPIC_API_KEY`` : clé d'API (console.anthropic.com) — sans clé, l'assistant est désactivé ;
* ``KODE_IA_MODELE`` : modèle utilisé (par défaut ``claude-opus-5-5``) ;
* ``KODE_IA`` : ``0`` pour désactiver l'assistant même si une clé est présente.
"""
from __future__ import annotations

import os
import re

from flask import current_app

from .engine.formula import XLError
from .models import BusinessPlan

DEFAULT_MODEL = "claude-opus-5-5"
FALLBACK_BETA = "server-side-fallback-2026-07-01"

SYSTEM_PROMPT = """Tu es l'assistant IA de Kode eBPx, un ERP de business plans utilisé par des analystes financiers \
et des chargés d'affaires. Tu travailles sur un business plan précis dont les données te sont fournies : \
les valeurs calculées de chaque onglet du modèle financier (avec l'adresse de chaque cellule), les hypothèses \
modifiées par l'utilisateur et le texte du document rédigé.

Règles :
- Réponds en français, de façon claire et professionnelle, comme un analyste financier expérimenté.
- Appuie chaque chiffre que tu cites sur les données fournies ; ne l'invente jamais. Si une donnée manque, dis-le.
- Les montants du modèle sont exprimés dans l'unité indiquée (souvent en milliers) : convertis avec soin \
(par exemple 15 713 610 KFCFA = 15 714 M FCFA) et précise toujours l'unité.
- Écris les nombres à la française (espace pour les milliers, virgule décimale).
- Distingue ce que disent les chiffres de ton interprétation, et signale les incohérences ou les points fragiles.
- Ne donne pas de conseil juridique ou fiscal définitif : signale ce qui doit être confirmé par un spécialiste."""

MARKUP_GUIDE = """Le document utilise un langage de rédaction simple :
- `## Section`, `### Intertitre`, paragraphes séparés par une ligne vide, `**gras**`, `*italique*`,
  listes `- élément` ou `1. élément`.
- Valeur liée au modèle : `{{=Feuille!C60 ÷1000 0}}` (échelle facultative ÷1000 ou ÷1000000 ; formats 0, 0,0,
  0,00, %, 0,0%). Exemple : `{{=Résultat!E13 ÷1000}} M FCFA`, `{{=Trésorerie!C61 0,0%}}`.
  Utilise uniquement des adresses de cellules présentes dans les données fournies.
- Tableau : un bloc `[[tableau` … `]]` avec `colonnes: A | B | C`, `échelle: 1000`,
  `ligne: Libellé | Feuille!C13:H13`, `total: Libellé | Feuille!C29:H29`, `note: …`.
- Encadré : `::: encadré Titre` … `:::`.
Conserve tels quels les blocs `[[…]]`, les valeurs `{{=…}}` et les encadrés existants, sauf demande contraire."""


class AIError(Exception):
    pass


def model_name() -> str:
    return os.environ.get("KODE_IA_MODELE") or current_app.config.get("AI_MODEL") or DEFAULT_MODEL


def is_enabled() -> bool:
    if os.environ.get("KODE_IA", "1").strip() in ("0", "non", "false"):
        return False
    return bool(current_app.config.get("AI_CLIENT_FACTORY") or os.environ.get("ANTHROPIC_API_KEY")
                or os.environ.get("ANTHROPIC_AUTH_TOKEN"))


def _client():
    factory = current_app.config.get("AI_CLIENT_FACTORY")  # tests : client simulé
    if factory:
        return factory()
    try:
        import anthropic
    except ImportError as e:  # pragma: no cover
        raise AIError("Le module « anthropic » n'est pas installé (pip install -r requirements.txt).") from e
    return anthropic.Anthropic()


# ---------------------------------------------------------------------------
# Données du business plan transmises à l'assistant
# ---------------------------------------------------------------------------
def _fmt(v) -> str:
    if isinstance(v, bool):
        return "VRAI" if v else "FAUX"
    if isinstance(v, XLError):
        return v.code
    if isinstance(v, float):
        if v.is_integer():
            return str(int(v))
        return f"{v:.4f}".rstrip("0").rstrip(".") if abs(v) < 100 else str(round(v))
    return str(v).replace("\n", " ").strip()


def bp_context(bp: BusinessPlan) -> str:
    """Texte décrivant le business plan : identité, indicateurs, saisies et valeurs de tous les onglets."""
    from .document import split_sections
    from .services import bp_config, compute, document_text, kpis

    model, values, overrides = compute(bp)
    cfg = bp_config(bp)
    c = bp.client
    lines = [
        "# BUSINESS PLAN",
        f"Client : {c.name} ({c.city or ''} {c.country or ''}) — domaine : {c.domain.name}",
        f"Business plan : {bp.name}, version {bp.version}, statut : {bp.status_label}",
        f"Modèle : {bp.template.name} ; devise {bp.template.currency_code}, montants en "
        f"{cfg.get('unit_label') or bp.template.amount_unit}",
        "",
        "## Indicateurs clés",
    ]
    for k in kpis(bp, values):
        lines.append(f"- {k['label']} ({k['ref']}) : {k['text']}")
    user_values = [v for v in bp.values]
    lines += ["", f"## Hypothèses modifiées par l'utilisateur ({len(user_values)})"]
    for v in user_values[:200]:
        meta = model.cells.get((v.sheet, v.cell))
        default = (meta.formula or meta.value) if meta else None
        lines.append(f"- {v.sheet}!{v.cell} : {_fmt(v.get())} (modèle : {_fmt(default)})")
    lines += ["", "## Valeurs calculées des onglets", "Format : Feuille!ligne | libellé | cellule=valeur …"]
    by_row: dict = {}
    for (sheet, addr), val in values.items():
        if val is None or val == "":
            continue
        m = re.match(r"([A-Z]+)(\d+)$", addr)
        if not m:
            continue
        by_row.setdefault(sheet, {}).setdefault(int(m.group(2)), []).append((m.group(1), val))
    for sheet in model.sheet_names:
        rows = by_row.get(sheet)
        if not rows:
            continue
        lines.append(f"\n### Onglet {sheet}")
        for r in sorted(rows):
            cells = sorted(rows[r], key=lambda x: (len(x[0]), x[0]))
            label = next((_fmt(v) for col, v in cells if col == "A"), "")
            rest = [f"{col}{r}={_fmt(v)}" for col, v in cells if col != "A"]
            if not rest and len(label) > 300:
                label = label[:300] + "…"
            lines.append(f"{sheet}!{r} | {label}" + (" | " + " ; ".join(rest) if rest else ""))
    _, sections = split_sections(document_text(bp))
    if sections:
        lines += ["", "## Chapitres du document rédigé"] + [f"- {t}" for t, _ in sections]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Appel de l'API
# ---------------------------------------------------------------------------
def _ask(bp: BusinessPlan, messages: list[dict], task: str, effort: str = "medium", max_tokens: int = 32000) -> str:
    if not is_enabled():
        raise AIError("Assistant IA non configuré : renseignez ANTHROPIC_API_KEY dans config.env.")
    try:
        import anthropic
    except ImportError:  # pragma: no cover
        anthropic = None
    client = _client()
    system = [
        {"type": "text", "text": SYSTEM_PROMPT},
        # données du business plan : stables d'une question à l'autre, donc mises en cache
        {"type": "text", "text": bp_context(bp), "cache_control": {"type": "ephemeral"}},
        {"type": "text", "text": task},
    ]
    try:
        with client.beta.messages.stream(
            model=model_name(),
            max_tokens=max_tokens,
            system=system,
            messages=messages,
            output_config={"effort": effort},
            betas=[FALLBACK_BETA],
            fallbacks="default",  # en cas de refus, l'API relance la demande sur un autre modèle
        ) as stream:
            response = stream.get_final_message()
    except Exception as e:  # erreurs de l'API : message lisible pour l'utilisateur
        raise AIError(_error_message(e, anthropic)) from e
    if response.stop_reason == "refusal":
        raise AIError("L'assistant a refusé de traiter cette demande. Reformulez-la.")
    text = "".join(b.text for b in response.content if getattr(b, "type", "") == "text").strip()
    if not text:
        raise AIError("L'assistant n'a pas renvoyé de réponse.")
    if response.stop_reason == "max_tokens":
        text += "\n\n*(Réponse tronquée : demande trop longue.)*"
    return text


def _error_message(e: Exception, anthropic) -> str:
    if anthropic is not None:
        if isinstance(e, anthropic.AuthenticationError):
            return "Clé d'API Anthropic refusée : vérifiez ANTHROPIC_API_KEY dans config.env."
        if isinstance(e, anthropic.PermissionDeniedError):
            return "La clé d'API Anthropic n'a pas accès à ce modèle."
        if isinstance(e, anthropic.RateLimitError):
            return "Limite d'utilisation de l'API atteinte : réessayez dans quelques instants."
        if isinstance(e, anthropic.APIConnectionError):
            return "Impossible de joindre l'API Anthropic (connexion Internet ou proxy)."
        if isinstance(e, anthropic.APIStatusError):
            return f"Erreur de l'API Anthropic ({e.status_code}) : {getattr(e, 'message', e)}"
    return f"Erreur de l'assistant IA : {e}"


# ---------------------------------------------------------------------------
# Fonctions de l'assistant
# ---------------------------------------------------------------------------
def chat(bp: BusinessPlan, history: list[tuple[str, str]], question: str) -> str:
    """Question libre sur le business plan ; ``history`` : échanges précédents (rôle, texte)."""
    messages = [{"role": r, "content": t} for r, t in history[-20:] if r in ("user", "assistant") and t]
    messages.append({"role": "user", "content": question})
    return _ask(bp, messages, "Réponds à la question de l'utilisateur sur ce business plan. "
                              "Sois concis : quelques paragraphes ou une courte liste, sauf demande contraire.")


ANALYSIS_REQUEST = (
    "Rédige une analyse critique de ce business plan pour un comité de crédit ou d'investissement : "
    "1) rentabilité et création de valeur (VAN, TRI, marges, point mort) ; 2) solvabilité et trésorerie "
    "(service de la dette, besoins de financement, creux de trésorerie) ; 3) hypothèses les plus sensibles et "
    "celles qui paraissent optimistes ou fragiles ; 4) principaux risques et parades ; 5) incohérences ou "
    "données manquantes à vérifier ; 6) recommandations. Cite les chiffres du modèle."
)


def analyse(bp: BusinessPlan) -> str:
    """Analyse des chiffres et des risques, rédigée dans le langage du document (insérable comme chapitre)."""
    task = ("Écris ta réponse dans le langage du document décrit ci-dessous, sans titre de premier niveau (#) : "
            "elle pourra être insérée telle quelle comme chapitre. Utilise des valeurs liées {{=…}} pour les "
            "chiffres clés, afin qu'ils se mettent à jour avec le modèle.\n\n" + MARKUP_GUIDE)
    return _strip_fences(_ask(bp, [{"role": "user", "content": ANALYSIS_REQUEST}], task, effort="high"))


def rewrite_section(bp: BusinessPlan, title: str, content: str, instruction: str) -> str:
    """Propose une nouvelle version d'un chapitre du document selon la consigne de l'utilisateur."""
    task = ("Tu modifies un chapitre du document rédigé du business plan. Renvoie uniquement le nouveau contenu "
            "du chapitre (sans son titre, sans commentaire avant ou après, sans bloc de code), dans le langage "
            "du document décrit ci-dessous.\n\n" + MARKUP_GUIDE)
    prompt = (f"Chapitre : {title or '(chapitre sans titre)'}\n\nContenu actuel :\n<<<\n{content}\n>>>\n\n"
              f"Consigne : {instruction.strip() or 'Améliore la rédaction et complète avec les chiffres du modèle.'}")
    return _strip_fences(_ask(bp, [{"role": "user", "content": prompt}], task, effort="high"))


def _strip_fences(text: str) -> str:
    t = text.strip()
    m = re.match(r"^```[a-zA-Z]*\n(.*)\n```$", t, re.S)
    return (m.group(1) if m else t).strip()
