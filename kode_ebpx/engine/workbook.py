"""Modèle de business plan : lecture d'un classeur Excel, calcul, export.

Un *modèle* (template) est un classeur Excel quelconque. Le moteur :

* repère les cellules de saisie (constantes numériques, ou police bleue
  selon la convention « Bleu = donnée d'entrée ») ;
* recalcule toutes les formules avec les valeurs propres à chaque
  business plan (les « surcharges ») ;
* réécrit un classeur Excel complet, formules conservées, pour l'export.
"""
from __future__ import annotations

import io
import re
import threading
from collections import defaultdict, deque
from dataclasses import dataclass, field
from datetime import date

import openpyxl
from openpyxl.utils.cell import get_column_letter

from .formula import CIRC, CompiledFormula, XLError, compile_formula, parse_cell

INPUT_FONT_COLORS = {"FF0000FF", "000000FF", "0000FF"}
HIGHLIGHT_FILLS = {"FFFFFF00"}  # fond jaune = hypothèse critique

PLACEHOLDER_RE = re.compile(r"\{\{\s*([a-zA-Z_.]+)\s*\}\}")


def _rgb(color):
    if color is None:
        return None
    try:
        rgb = color.rgb
    except AttributeError:
        return None
    if isinstance(rgb, str) and len(rgb) in (6, 8):
        return rgb.upper()
    return None


@dataclass
class CellInfo:
    sheet: str
    addr: str
    row: int
    col: int
    value: object = None  # constante (si pas de formule)
    formula: str | None = None
    number_format: str = "General"
    bold: bool = False
    italic: bool = False
    font_color: str | None = None
    fill: str | None = None
    align: str | None = None
    indent: int = 0
    wrap: bool = False
    is_input: bool = False
    critical: bool = False


@dataclass
class SheetInfo:
    name: str
    max_row: int
    max_col: int
    col_widths: dict = field(default_factory=dict)
    merged: list = field(default_factory=list)  # (min_row, min_col, max_row, max_col)
    hidden_cols: set = field(default_factory=set)
    hidden_rows: set = field(default_factory=set)
    freeze: str | None = None
    roles: dict = field(default_factory=dict)  # n° de ligne -> rôle (voir ROW_ROLES)
    kind: str = "calcul"  # texte | saisie | calcul


ROW_ROLES = {
    "titre": "Titre de l'onglet",
    "soustitre": "Sous-titre",
    "section": "Titre de section",
    "entete": "En-tête de colonnes",
    "ligne": "Ligne de données",
    "total": "Total / résultat clé",
    "texte": "Texte / commentaire",
    "vide": "Ligne vide",
}


def _cell_from_openpyxl(sheet_name, c) -> CellInfo:
    ci = CellInfo(sheet_name, c.coordinate, c.row, c.column)
    v = c.value
    if isinstance(v, str) and v.startswith("="):
        ci.formula = v
    elif v is not None and not isinstance(v, (str, int, float, bool)) and hasattr(v, "text"):  # ArrayFormula
        ci.formula = getattr(v, "text", None)
    elif v is not None and not isinstance(v, (str, int, float, bool)):
        ci.value = str(v)  # dates : conservées en texte
    else:
        ci.value = v
    ci.number_format = c.number_format or "General"
    f = c.font
    if f is not None:
        ci.bold = bool(f.b)
        ci.italic = bool(f.i)
        ci.font_color = _rgb(f.color)
    fill = _rgb(c.fill.fgColor) if c.fill is not None and c.fill.fill_type else None
    ci.fill = fill if fill not in ("00000000",) else None
    if c.alignment is not None:
        ci.align = c.alignment.horizontal
        ci.indent = int(c.alignment.indent or 0)
        ci.wrap = bool(c.alignment.wrap_text)
    is_num_const = ci.formula is None and isinstance(ci.value, (int, float)) and not isinstance(ci.value, bool)
    blue = ci.font_color in INPUT_FONT_COLORS
    ci.is_input = is_num_const or (blue and (ci.formula is not None or (ci.value is not None and not isinstance(ci.value, str))))
    ci.critical = ci.fill in HIGHLIGHT_FILLS
    return ci


def parse_xlsx(data: bytes) -> tuple[list[SheetInfo], dict]:
    """Lit un classeur Excel et renvoie sa définition (onglets, cellules)."""
    wb = openpyxl.load_workbook(io.BytesIO(data), data_only=False)
    sheets, cells = [], {}
    for ws in wb.worksheets:
        info = SheetInfo(ws.title, ws.max_row, ws.max_column)
        for key, dim in ws.column_dimensions.items():
            if dim.width:
                info.col_widths[key] = dim.width
            if dim.hidden:
                info.hidden_cols.add(key)
        for r, dim in ws.row_dimensions.items():
            if dim.hidden:
                info.hidden_rows.add(r)
        for mr in ws.merged_cells.ranges:
            info.merged.append((mr.min_row, mr.min_col, mr.max_row, mr.max_col))
        info.freeze = ws.freeze_panes if isinstance(ws.freeze_panes, str) else None
        sheets.append(info)
        for row in ws.iter_rows():
            for c in row:
                has_fill = c.has_style and c.fill is not None and c.fill.fill_type and _rgb(c.fill.fgColor) not in (None, "00000000")
                if c.value is None and not has_fill:
                    continue
                cells[(ws.title, c.coordinate)] = _cell_from_openpyxl(ws.title, c)
    model = TemplateModel(sheets, cells)
    for info in sheets:
        info.roles = classify_rows(model, info.name)
        info.kind = classify_sheet(model, info.name)
    return sheets, cells


def _is_num_cell(c: CellInfo) -> bool:
    return c.formula is not None or (isinstance(c.value, (int, float)) and not isinstance(c.value, bool))


def note_columns(model: "TemplateModel", sheet: str) -> set[int]:
    """Colonnes de commentaires : uniquement du texte (et assez long) sur la feuille."""
    texts, nums = defaultdict(int), defaultdict(int)
    for c in model.cells.values():
        if c.sheet != sheet or c.col == 1:
            continue
        if _is_num_cell(c):
            nums[c.col] += 1
        elif isinstance(c.value, str) and len(c.value) > 25:
            texts[c.col] += 1
    return {col for col, n in texts.items() if nums.get(col, 0) == 0 and n >= 2}


def classify_rows(model: "TemplateModel", sheet: str) -> dict:
    """Détermine le rôle de chaque ligne d'un onglet (heuristique, modifiable ensuite)."""
    by_row = defaultdict(list)
    for c in model.cells.values():
        if c.sheet == sheet:
            by_row[c.row].append(c)
    notes = note_columns(model, sheet)
    roles = {}
    first_text_seen = 0
    for r in sorted(by_row):
        cs = sorted(by_row[r], key=lambda c: c.col)
        valued = [c for c in cs if c.value not in (None, "") or c.formula]
        if not valued:
            roles[r] = "vide"
            continue
        main = [c for c in valued if c.col not in notes]
        nums = [c for c in main if _is_num_cell(c)]
        dark = any(c.fill and c.fill not in HIGHLIGHT_FILLS and c.fill not in ("FFF2E6D0",) and
                   c.font_color in ("FFFFFFFF",) for c in cs) or any(
            c.fill and c.fill.startswith("FF") and _dark(c.fill) for c in cs)
        a = next((c for c in main if c.col == 1), None)
        others_text = [c for c in main if c.col > 1 and isinstance(c.value, str)]
        if dark and not nums:
            roles[r] = "entete" if others_text else "section"
            continue
        if not nums:
            if not others_text and a is not None and first_text_seen < 2 and r <= 3:
                roles[r] = "titre" if first_text_seen == 0 else "soustitre"
                first_text_seen += 1
            elif others_text and a is None:
                roles[r] = "entete"
            elif others_text and all(len(c.value) <= 20 for c in others_text) and len(others_text) >= 2:
                roles[r] = "entete"
            else:
                roles[r] = "texte"
            continue
        is_total = (a is not None and (a.bold or (isinstance(a.value, str) and a.value.strip().startswith("▸")))) or any(
            c.fill == "FFF2E6D0" for c in nums)
        roles[r] = "total" if is_total else "ligne"
    return roles


def _dark(rgb: str) -> bool:
    try:
        r, g, b = int(rgb[2:4], 16), int(rgb[4:6], 16), int(rgb[6:8], 16)
    except ValueError:
        return False
    return (0.299 * r + 0.587 * g + 0.114 * b) < 110


def classify_sheet(model: "TemplateModel", sheet: str) -> str:
    cs = [c for c in model.cells.values() if c.sheet == sheet]
    if not any(_is_num_cell(c) for c in cs):
        return "texte"
    n_in = sum(1 for c in cs if c.is_input)
    n_f = sum(1 for c in cs if c.formula)
    return "saisie" if n_in >= n_f else "calcul"


class TemplateModel:
    """Modèle de business plan en mémoire : onglets + cellules (valeurs, formules, styles)."""

    def __init__(self, sheets, cells=None):
        if isinstance(sheets, (bytes, bytearray)):  # compatibilité : classeur Excel brut
            sheets, cells = parse_xlsx(bytes(sheets))
        self.sheets: list[SheetInfo] = list(sheets)
        self.cells: dict[tuple[str, str], CellInfo] = dict(cells or {})
        self.formulas: dict[tuple[str, str], CompiledFormula] = {
            k: compile_formula(c.formula, c.sheet) for k, c in self.cells.items() if c.formula
        }
        self.sheet_names = [s.name for s in self.sheets]
        self._order_cache: dict[frozenset, tuple[list, set]] = {}
        self._lock = threading.Lock()

    @classmethod
    def from_xlsx(cls, data: bytes) -> "TemplateModel":
        sheets, cells = parse_xlsx(data)
        return cls(sheets, cells)

    # ------------------------------------------------------------------
    def sheet(self, name: str) -> SheetInfo | None:
        for s in self.sheets:
            if s.name == name:
                return s
        return None

    def input_cells(self, sheet: str | None = None):
        return [c for c in self.cells.values() if c.is_input and (sheet is None or c.sheet == sheet)]

    def default_value(self, sheet: str, addr: str):
        c = self.cells.get((sheet, addr))
        return None if c is None else c.value

    # ------------------------------------------------------------------
    def _order(self, overridden: frozenset):
        """Ordre topologique des formules actives (mis en cache)."""
        with self._lock:
            hit = self._order_cache.get(overridden)
            if hit is not None:
                return hit
            active = {k: f for k, f in self.formulas.items() if k not in overridden}
            indeg = {k: 0 for k in active}
            users = defaultdict(list)
            for k, f in active.items():
                for dep in f.refs:
                    if dep in active and dep != k:
                        indeg[k] += 1
                        users[dep].append(k)
                    elif dep == k:
                        indeg[k] += 10**9  # auto-référence
            queue = deque(k for k, d in indeg.items() if d == 0)
            order = []
            while queue:
                k = queue.popleft()
                order.append(k)
                for u in users[k]:
                    indeg[u] -= 1
                    if indeg[u] == 0:
                        queue.append(u)
            cyclic = set(active) - set(order)
            if len(self._order_cache) > 256:
                self._order_cache.clear()
            self._order_cache[overridden] = (order, cyclic)
            return order, cyclic

    def evaluate(self, overrides: dict | None = None) -> dict:
        """Calcule toutes les cellules. Renvoie {(feuille, adresse): valeur}.

        Les erreurs sont renvoyées sous forme d'instances ``XLError``.
        """
        overrides = overrides or {}
        values: dict = {}
        for k, c in self.cells.items():
            if c.formula is None:
                values[k] = c.value
        for k, v in overrides.items():
            values[k] = v
        names = set(self.sheet_names)

        def get(sheet, addr):
            if sheet not in names:
                raise XLError("#REF!")
            v = values.get((sheet, addr))
            if isinstance(v, XLError):
                raise v
            return v

        order, cyclic = self._order(frozenset(k for k in overrides if k in self.formulas))
        for k in cyclic:
            values[k] = XLError(CIRC)
        for k in order:
            try:
                values[k] = self.formulas[k](get)
            except XLError as e:
                values[k] = e
            except RecursionError:  # pragma: no cover
                values[k] = XLError("#NUM!")
        return values

    # ------------------------------------------------------------------
    def export(self, overrides: dict, context: dict | None = None, values: dict | None = None,
               text_cells: dict | None = None) -> bytes:
        """Génère le classeur Excel du business plan à partir de la définition.

        ``values`` fourni => « valeurs figées » ; sinon les formules sont écrites
        et Excel recalcule à l'ouverture.
        """
        from openpyxl.styles import Alignment, Font, PatternFill

        wb = openpyxl.Workbook()
        wb.remove(wb.active)
        text_cells = text_cells or {}
        styles: dict = {}
        for info in self.sheets:
            ws = wb.create_sheet(info.name[:31])
            for col, w in info.col_widths.items():
                ws.column_dimensions[col].width = w
                if col in info.hidden_cols:
                    ws.column_dimensions[col].hidden = True
            for r in info.hidden_rows:
                ws.row_dimensions[r].hidden = True
            for (r1, c1, r2, c2) in info.merged:
                ws.merge_cells(start_row=r1, start_column=c1, end_row=r2, end_column=c2)
            if info.freeze:
                ws.freeze_panes = info.freeze
        for (sheet, addr), c in self.cells.items():
            ws = wb[sheet[:31]]
            cell = ws[addr]
            if type(cell).__name__ == "MergedCell":
                continue
            key = (sheet, addr)
            if key in overrides:
                v = overrides[key]
            elif c.formula:
                if values is not None:
                    r = values.get(key)
                    v = r.code if isinstance(r, XLError) else r
                else:
                    v = c.formula
            else:
                v = c.value
            label = text_cells.get(f"{sheet}!{addr}")
            if label:
                v = label
            if isinstance(v, str) and "{{" in v and context:
                v = fill_placeholders(v, context)
            cell.value = v
            sk = (c.bold, c.italic, c.font_color, c.fill, c.align, c.indent, c.wrap)
            st = styles.get(sk)
            if st is None:
                st = (
                    Font(bold=c.bold, italic=c.italic, color=c.font_color) if (c.bold or c.italic or c.font_color) else None,
                    PatternFill("solid", fgColor=c.fill) if c.fill else None,
                    Alignment(horizontal=c.align, indent=c.indent, wrap_text=c.wrap or None, vertical="center")
                    if (c.align or c.indent or c.wrap) else None,
                )
                styles[sk] = st
            if st[0] is not None:
                cell.font = st[0]
            if st[1] is not None:
                cell.fill = st[1]
            if st[2] is not None:
                cell.alignment = st[2]
            if c.number_format and c.number_format != "General":
                cell.number_format = c.number_format
        wb.calculation.fullCalcOnLoad = True
        out = io.BytesIO()
        wb.save(out)
        return out.getvalue()


def fill_placeholders(text: str, context: dict) -> str:
    def rep(m):
        return str(context.get(m.group(1), m.group(0)))

    return PLACEHOLDER_RE.sub(rep, text)


# --------------------------------------------------------------------------
# Cache des modèles analysés (clé : identifiant + empreinte)
# --------------------------------------------------------------------------
_CACHE: dict = {}
_CACHE_LOCK = threading.Lock()


def load_model(key, loader) -> TemplateModel:
    """Modèle en cache ; ``loader()`` construit le TemplateModel si absent."""
    with _CACHE_LOCK:
        m = _CACHE.get(key)
        if m is None:
            m = loader()
            if len(_CACHE) > 16:
                _CACHE.clear()
            _CACHE[key] = m
        return m


# --------------------------------------------------------------------------
# Mise en forme des nombres (affichage web, à la française)
# --------------------------------------------------------------------------
def _group(intpart: str) -> str:
    out = []
    while len(intpart) > 3:
        out.insert(0, intpart[-3:])
        intpart = intpart[:-3]
    out.insert(0, intpart)
    return " ".join(out)


def format_value(v, number_format: str = "General") -> str:
    if v is None:
        return ""
    if isinstance(v, XLError):
        return v.code
    if isinstance(v, bool):
        return "VRAI" if v else "FAUX"
    if isinstance(v, (date,)):
        return v.strftime("%d/%m/%Y")
    if not isinstance(v, (int, float)):
        return str(v)
    fmt = (number_format or "General").split(";")
    section = fmt[0]
    if v < 0 and len(fmt) > 1:
        section = fmt[1]
    elif v == 0 and len(fmt) > 2:
        section = fmt[2]
        if not re.search(r"[0#]", section):
            return re.sub(r'[\\"_*]', "", section).strip() or "-"
    if section == "General" or section == "@":
        if isinstance(v, float):
            if abs(v) >= 1e15 or (v != 0 and abs(v) < 1e-6):
                return f"{v:.4g}"
            s = f"{v:,.6f}".rstrip("0").rstrip(".")
            ip, _, dp = s.replace(",", "").partition(".")
            neg = ip.startswith("-")
            ip = ip.lstrip("-")
            return ("-" if neg else "") + _group(ip) + ("," + dp if dp else "")
        neg = v < 0
        return ("-" if neg else "") + _group(str(abs(v)))
    pct = "%" in section
    x = v * 100 if pct else v
    m = re.search(r"[0#,]*\.?([0#]*)", section.replace('"', ""))
    dec_m = re.search(r"\.([0#]+)", section)
    decimals = len(dec_m.group(1)) if dec_m else 0
    paren = section.strip().startswith("\\(") or section.strip().startswith("(")
    neg = x < 0 and not (paren and len(fmt) > 1 and v < 0)
    s = f"{abs(x):.{decimals}f}"
    ip, _, dp = s.partition(".")
    txt = _group(ip) + ("," + dp if dp else "")
    if pct:
        txt += " %"
    if v < 0 and len(fmt) > 1 and paren:
        return f"({txt})"
    if neg or (v < 0 and len(fmt) == 1):
        return "-" + txt
    del m
    return txt


def col_letter(i: int) -> str:
    return get_column_letter(i)


__all__ = [
    "TemplateModel",
    "parse_xlsx",
    "classify_rows",
    "note_columns",
    "ROW_ROLES",
    "CellInfo",
    "SheetInfo",
    "XLError",
    "load_model",
    "format_value",
    "fill_placeholders",
    "parse_cell",
    "col_letter",
]
