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


class TemplateModel:
    """Représentation en mémoire d'un classeur modèle."""

    def __init__(self, data: bytes):
        self.data = data
        wb = openpyxl.load_workbook(io.BytesIO(data), data_only=False)
        self.sheets: list[SheetInfo] = []
        self.cells: dict[tuple[str, str], CellInfo] = {}
        self.formulas: dict[tuple[str, str], CompiledFormula] = {}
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
            self.sheets.append(info)
            for row in ws.iter_rows():
                for c in row:
                    has_style = c.has_style and (c.fill is not None and _rgb(c.fill.fgColor) not in (None, "00000000"))
                    if c.value is None and not has_style:
                        continue
                    ci = CellInfo(ws.title, c.coordinate, c.row, c.column)
                    v = c.value
                    if isinstance(v, str) and v.startswith("="):
                        ci.formula = v
                    elif hasattr(v, "text") and not isinstance(v, str):  # ArrayFormula
                        ci.formula = getattr(v, "text", None)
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
                    is_num_const = ci.formula is None and isinstance(v, (int, float)) and not isinstance(v, bool)
                    blue = ci.font_color in INPUT_FONT_COLORS
                    ci.is_input = is_num_const or (blue and (ci.formula is not None or (v is not None and not isinstance(v, str))))
                    ci.critical = ci.fill in HIGHLIGHT_FILLS
                    self.cells[(ws.title, c.coordinate)] = ci
                    if ci.formula:
                        self.formulas[(ws.title, c.coordinate)] = compile_formula(ci.formula, ws.title)
        self.sheet_names = [s.name for s in self.sheets]
        self._order_cache: dict[frozenset, tuple[list, set]] = {}
        self._lock = threading.Lock()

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
    def export(self, overrides: dict, context: dict | None = None, values: dict | None = None) -> bytes:
        """Classeur Excel du business plan.

        ``values`` fourni => export « valeurs figées » (formules remplacées
        par leur résultat) ; sinon les formules sont conservées et Excel
        recalcule à l'ouverture.
        """
        wb = openpyxl.load_workbook(io.BytesIO(self.data))
        for (sheet, addr), v in overrides.items():
            if sheet in wb.sheetnames:
                wb[sheet][addr].value = v
        for ws in wb.worksheets:
            for row in ws.iter_rows():
                for c in row:
                    v = c.value
                    if values is not None and isinstance(v, str) and v.startswith("="):
                        r = values.get((ws.title, c.coordinate))
                        c.value = r.code if isinstance(r, XLError) else r
                    elif isinstance(v, str) and "{{" in v and context:
                        c.value = fill_placeholders(v, context)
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


def load_model(key, data: bytes) -> TemplateModel:
    with _CACHE_LOCK:
        m = _CACHE.get(key)
        if m is None:
            m = TemplateModel(data)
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
    "CellInfo",
    "SheetInfo",
    "XLError",
    "load_model",
    "format_value",
    "fill_placeholders",
    "parse_cell",
    "col_letter",
]
