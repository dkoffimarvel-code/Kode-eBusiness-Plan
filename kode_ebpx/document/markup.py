"""Langage de rédaction des documents de business plan.

Un document est un texte simple, proche du Markdown, enrichi de références
aux données du business plan :

* en-tête ``---`` … ``---`` : ``titre:``, ``sous-titre:``, ``surtitre:``, ``lieu:``,
  ``mention:``, ``pied:`` (pied de page), ``filigrane:`` (``auto``, ``aucun`` ou un texte) ;
* ``# Titre``, ``## Sous-titre``, ``### Intertitre`` ; paragraphes ; ``**gras**``, ``*italique*`` ;
* listes ``- élément`` et ``1. élément`` ;
* valeur du modèle dans le texte : ``{{=Feuille!C60 ÷1000 0}}`` (diviseur et format facultatifs :
  ``0``, ``0,0``, ``0,00``, ``%``, ``0,0%``…) ; champs ``{{client.nom}}``, ``{{date}}``… ;
* blocs ``[[tableau …]]``, ``[[graphique …]]``, ``[[indicateurs …]]``, ``[[organigramme …]]``,
  ``[[sommaire]]``, ``[[saut de page]]`` ;
* encadrés ``::: encadré Titre`` … ``:::`` et cadrans SWOT ``::: forces``, ``::: faiblesses``,
  ``::: opportunités``, ``::: menaces``.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

BOX_KINDS = {
    "encadré": "encadre", "encadre": "encadre", "forces": "forces", "faiblesses": "faiblesses",
    "opportunités": "opportunites", "opportunites": "opportunites", "menaces": "menaces",
}
BOX_TITLES = {"forces": "FORCES", "faiblesses": "FAIBLESSES", "opportunites": "OPPORTUNITÉS", "menaces": "MENACES"}


@dataclass
class Block:
    kind: str  # h1 h2 h3 p ul ol box table chart kpis org toc pagebreak
    text: str = ""
    items: list = field(default_factory=list)
    children: list = field(default_factory=list)
    opts: dict = field(default_factory=dict)
    rows: list = field(default_factory=list)
    line: int = 0


@dataclass
class Document:
    meta: dict
    blocks: list

    def headings(self, level=1):
        return [b.text for b in self.blocks if b.kind == f"h{level}"]


_LIST_RE = re.compile(r"^(\s*)(?:([-*•])|(\d+)[.)])\s+(.*)$")


def parse(text: str) -> Document:
    lines = (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    meta = {}
    i = 0
    if lines and lines[0].strip() == "---":
        j = 1
        while j < len(lines) and lines[j].strip() != "---":
            if ":" in lines[j]:
                k, v = lines[j].split(":", 1)
                meta[k.strip().lower()] = v.strip()
            j += 1
        i = j + 1
    blocks, _ = _parse_blocks(lines, i, len(lines), top=True)
    return Document(meta, blocks)


def _parse_blocks(lines, i, end, top=False):
    blocks = []
    para: list[str] = []

    def flush():
        if para:
            blocks.append(Block("p", " ".join(s.strip() for s in para)))
            para.clear()

    while i < end:
        raw = lines[i]
        s = raw.strip()
        if not s:
            flush()
            i += 1
            continue
        if s.startswith(":::"):
            flush()
            if s == ":::":  # fin de cadre (géré par l'appelant)
                return blocks, i
            head = s[3:].strip()
            kind, _, title = head.partition(" ")
            box = BOX_KINDS.get(kind.lower(), "encadre")
            # cherche la fin du cadre
            j, depth = i + 1, 1
            while j < end:
                t = lines[j].strip()
                if t.startswith(":::"):
                    depth += -1 if t == ":::" else 1
                    if depth == 0:
                        break
                j += 1
            children, _ = _parse_blocks(lines, i + 1, j)
            blocks.append(Block("box", title.strip(), children=children, opts={"style": box}, line=i + 1))
            i = j + 1
            continue
        if s.startswith("[["):
            flush()
            body = s[2:]
            if body.rstrip().endswith("]]"):
                content = [body.rstrip()[:-2]]
                i += 1
            else:
                content = [body]
                j = i + 1
                while j < end and lines[j].strip() != "]]":
                    content.append(lines[j])
                    j += 1
                i = j + 1
            blocks.append(_directive(content, i))
            continue
        m = re.match(r"^(#{1,3})\s+(.*)$", s)
        if m:
            flush()
            blocks.append(Block(f"h{len(m.group(1))}", m.group(2).strip(), line=i + 1))
            i += 1
            continue
        lm = _LIST_RE.match(raw)
        if lm and not para:
            ordered = lm.group(3) is not None
            items = []
            start = int(lm.group(3)) if ordered else 1
            while i < end:
                lm = _LIST_RE.match(lines[i])
                if lm and (lm.group(3) is not None) == ordered:
                    items.append(lm.group(4).strip())
                    i += 1
                elif lines[i].strip() and not _LIST_RE.match(lines[i]) and lines[i].startswith((" ", "\t")) and items:
                    items[-1] += " " + lines[i].strip()  # suite de l'élément
                    i += 1
                else:
                    break
            blocks.append(Block("ol" if ordered else "ul", items=items, opts={"start": start}))
            continue
        para.append(s)
        i += 1
    flush()
    return blocks, i


_TABLE_ROWS = {"ligne": "ligne", "total": "total", "gras": "gras", "sous": "sous", "section": "section",
               "entete": "entete", "en-tête": "entete"}
_OPTION_KEYS = {
    "table": {k: k for k in ("colonnes", "format", "largeurs", "note", "titre", "style")} | {
        "échelle": "echelle", "echelle": "echelle", "alignement": "alignement"},
    "chart": {k: k for k in ("type", "groupes", "axe", "format", "hauteur", "estimation", "surligne",
                             "unité", "titre")} | {
        "catégories": "categories", "categories": "categories", "repère": "repere", "repere": "repere",
        "étiquettes": "etiquettes", "etiquettes": "etiquettes", "légende": "legende", "legende": "legende",
        "échelle": "echelle", "echelle": "echelle"},
    "kpis": {},
    "org": {"légende": "legende", "legende": "legende"},
}


def _directive(content: list[str], line: int) -> Block:
    first = content[0].strip()
    name, _, rest = first.partition(" ")
    name = name.lower()
    if name in ("saut", "saut-de-page"):
        return Block("pagebreak")
    if name == "sommaire":
        return Block("toc", rest.strip())
    if name in ("scénario", "scenario"):
        sc = Block("scenario", rest.strip().lower(), line=line)
        for ln in content[1:]:
            ref, sep, val = ln.partition("=")
            if sep and ref.strip():
                sc.rows.append((ref.strip(), [v.strip() for v in val.split("|")]))
        return sc
    kind = {"tableau": "table", "graphique": "chart", "indicateurs": "kpis", "organigramme": "org"}.get(name)
    if kind is None:
        return Block("p", "[[" + " ".join(content) + "]]")
    b = Block(kind, line=line)
    if rest.strip():
        b.opts["titre"] = rest.strip()
    for ln in content[1:]:
        t = ln.strip()
        if not t or t.startswith("//"):
            continue
        if kind == "kpis" or (kind == "org" and ":" not in t.split("|")[0]):
            b.rows.append(("ligne", [p.strip() for p in t.split("|")]))
            continue
        key, sep, val = t.partition(":")
        key = key.strip().lower()
        val = val.strip()
        if sep and kind == "table" and key in _TABLE_ROWS:
            b.rows.append((_TABLE_ROWS[key], [p.strip() for p in val.split("|")]))
        elif sep and kind == "chart" and key in ("série", "serie"):
            b.rows.append(("serie", [p.strip() for p in val.split("|")]))
        elif sep and kind == "org" and key in ("direction", "tête", "tete"):
            b.rows.append(("tete" if key != "direction" else "direction", [p.strip() for p in val.split("|")]))
        elif sep and key in _OPTION_KEYS.get(kind, ()):
            b.opts[_OPTION_KEYS[kind][key]] = val
        else:
            b.rows.append(("ligne", [p.strip() for p in t.split("|")]))
    return b


# ---------------------------------------------------------------------------
# Texte enrichi : **gras**, *italique*, {{=valeur}}, {{champ}}
# ---------------------------------------------------------------------------
_INLINE_RE = re.compile(r"(\*\*.+?\*\*|\*[^*\s][^*]*?\*|\{\{.+?\}\})")


def inline_runs(text: str, resolve) -> list[tuple[str, bool, bool]]:
    """Découpe un texte en segments (texte, gras, italique), valeurs résolues."""
    out = []

    def walk(s, bold=False, italic=False):
        pos = 0
        for m in _INLINE_RE.finditer(s):
            if m.start() > pos:
                out.append((s[pos:m.start()], bold, italic))
            tok = m.group(0)
            if tok.startswith("**"):
                walk(tok[2:-2], True, italic)
            elif tok.startswith("{{"):
                out.append((resolve(tok[2:-2].strip()), bold, italic))
            else:
                walk(tok[1:-1], bold, True)
            pos = m.end()
        if pos < len(s):
            out.append((s[pos:], bold, italic))

    walk(text or "")
    merged: list = []
    for r in out:
        if r[0] == "":
            continue
        if merged and merged[-1][1:] == r[1:]:
            merged[-1] = (merged[-1][0] + r[0], r[1], r[2])
        else:
            merged.append(r)
    return merged


def split_sections(text: str) -> tuple[str, list[tuple[str, str]]]:
    """Texte -> (préambule, [(titre de chapitre, contenu)]) pour l'éditeur par chapitre."""
    lines = (text or "").replace("\r\n", "\n").split("\n")
    pre, sections, cur = [], [], None
    for ln in lines:
        if ln.startswith("# "):
            cur = [ln[2:].strip(), []]
            sections.append(cur)
        elif cur is None:
            pre.append(ln)
        else:
            cur[1].append(ln)
    return "\n".join(pre).strip("\n"), [(t, "\n".join(c).strip("\n")) for t, c in sections]


def join_sections(pre: str, sections: list[tuple[str, str]]) -> str:
    parts = [pre.strip("\n")] if pre.strip() else []
    for title, body in sections:
        if not title.strip():
            continue
        parts.append(f"# {title.strip()}\n\n{body.strip()}".rstrip())
    return "\n\n".join(parts) + "\n"
