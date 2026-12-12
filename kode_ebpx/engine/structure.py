"""Lignes ajoutées par l'utilisateur dans un onglet d'un business plan.

Chaque business plan peut compléter la structure de son modèle : une ligne
(ou un champ de saisie) est insérée après une ligne existante. Comme dans
Excel, les lignes suivantes descendent d'un cran et toutes les formules du
classeur sont réécrites ; un total dont la plage se termine sur la ligne de
référence est étendu pour englober la nouvelle ligne.

Les opérations sont conservées dans l'ordre où elles ont été faites et
rejouées sur la définition du modèle :

* ``{"op": "insert", "id": "l3", "sheet": "...", "after": 51, "kind": "ligne"|"champ",
  "texts": {"1": "libellé", "4": "unité", "10": "commentaire"}}``
* ``{"op": "delete", "sheet": "...", "row": 52}`` (ligne ajoutée uniquement).
"""
from __future__ import annotations

import copy
import re

from openpyxl.formula.tokenizer import Tokenizer
from openpyxl.utils.cell import get_column_letter

from .workbook import CellInfo, SheetInfo

_PART_RE = re.compile(r"^(\$?)([A-Za-z]{1,3})?(\$?)(\d+)?$")
_REF_ERR = "#REF!"


def _split_sheet(token: str):
    if "!" not in token:
        return None, token
    sheet, ref = token.rsplit("!", 1)
    name = sheet[1:-1].replace("''", "'") if sheet.startswith("'") and sheet.endswith("'") else sheet
    return (sheet, name), ref


def _parse_parts(ref: str):
    parts = ref.split(":")
    out = []
    for p in parts:
        m = _PART_RE.match(p)
        if not m or (m.group(2) is None and m.group(4) is None):
            return None
        out.append([m.group(1), m.group(2), m.group(3), int(m.group(4)) if m.group(4) else None])
    return out


def _fmt_parts(parts) -> str:
    return ":".join(f"{a}{c or ''}{b}{'' if r is None else r}" for a, c, b, r in parts)


def shift_rows_in_ref(ref: str, op: str, row: int):
    """Décale une référence (sans nom de feuille). ``None`` => référence détruite (#REF!).

    * ``op == "insert"`` : nouvelle ligne insérée *après* ``row`` ;
    * ``op == "delete"`` : la ligne ``row`` disparaît.
    """
    parts = _parse_parts(ref)
    if parts is None:
        return ref
    rows = [p[3] for p in parts]
    if any(r is None for r in rows):  # colonne entière (A:A) : rien à faire
        return ref
    if op == "insert":
        new = row + 1
        if len(parts) == 2:
            lo, hi = sorted(rows)
            for p in parts:
                if p[3] >= new:
                    p[3] += 1
            if lo < hi == row:  # total qui s'arrête sur la ligne de référence : on l'étend
                for p in parts:
                    if p[3] == row and p is parts[rows.index(hi)]:
                        p[3] = new
        else:
            if parts[0][3] >= new:
                parts[0][3] += 1
        return _fmt_parts(parts)
    # suppression
    if len(parts) == 2:
        lo, hi = sorted(rows)
        if lo == hi == row:
            return None
        i_hi = rows.index(hi)
        if lo <= row <= hi:
            parts[i_hi][3] -= 1
        else:
            for p in parts:
                if p[3] > row:
                    p[3] -= 1
        return _fmt_parts(parts)
    r = parts[0][3]
    if r == row:
        return None
    if r > row:
        parts[0][3] -= 1
    return _fmt_parts(parts)


def shift_formula(formula: str, formula_sheet: str, target_sheet: str, op: str, row: int) -> str:
    """Réécrit les références d'une formule visant ``target_sheet``."""
    if not formula or not formula.startswith("="):
        return formula
    try:
        tok = Tokenizer(formula)
    except Exception:  # formule non analysable : laissée telle quelle
        return formula
    changed = False
    out = []
    for t in tok.items:
        v = t.value
        if t.type == "OPERAND" and t.subtype == "RANGE":
            sh, ref = _split_sheet(v)
            sheet_name = sh[1] if sh else formula_sheet
            if sheet_name == target_sheet:
                nref = shift_rows_in_ref(ref, op, row)
                nv = _REF_ERR if nref is None else ((sh[0] + "!" if sh else "") + nref)
                if nv != v:
                    v, changed = nv, True
        out.append(v)
    return "=" + "".join(out) if changed else formula


def shift_config_ref(ref: str, target_sheet: str, op: str, row: int) -> str:
    """Décale une référence « Feuille!A1 » du paramétrage (indicateurs, graphique)."""
    if not ref or "!" not in ref:
        return ref
    sh, r = _split_sheet(ref)
    if sh[1] != target_sheet:
        return ref
    n = shift_rows_in_ref(r, op, row)
    return ref if n is None else f"{sh[0]}!{n}"


def _row_refs_only_self(formula: str, sheet: str, row: int) -> bool:
    """Vrai si la formule ne vise (en relatif) que des cellules de sa propre ligne."""
    try:
        tok = Tokenizer(formula)
    except Exception:
        return False
    for t in tok.items:
        if t.type == "OPERAND" and t.subtype == "RANGE":
            sh, ref = _split_sheet(t.value)
            parts = _parse_parts(ref)
            if parts is None:
                return False  # nom défini, etc.
            for dol_c, c, dol_r, r in parts:
                if r is None or dol_r:
                    continue  # ligne absolue ou colonne entière
                if (sh and sh[1] != sheet) or r != row:
                    return False
    return True


def _translate_row(formula: str, sheet: str, row: int) -> str:
    """Recopie vers le bas (ligne row -> row+1) des références relatives de la ligne."""
    tok = Tokenizer(formula)
    out = []
    for t in tok.items:
        v = t.value
        if t.type == "OPERAND" and t.subtype == "RANGE":
            sh, ref = _split_sheet(v)
            parts = _parse_parts(ref)
            if parts is not None and (sh is None or sh[1] == sheet):
                for p in parts:
                    if p[3] is not None and not p[2]:
                        p[3] += 1
                v = (sh[0] + "!" if sh else "") + _fmt_parts(parts)
        out.append(v)
    return "=" + "".join(out)


def _move(c: CellInfo, new_row: int) -> CellInfo:
    n = copy.copy(c)
    n.row = new_row
    n.addr = f"{get_column_letter(c.col)}{new_row}"
    return n


def _shift_rows_set(rows, op, row):
    out = set()
    for r in rows:
        if op == "insert":
            out.add(r + 1 if r > row else r)
        elif r != row:
            out.add(r - 1 if r > row else r)
    return out


def apply_ops(sheets: list[SheetInfo], cells: dict, ops: list[dict], notes_cols=None):
    """Rejoue les opérations de structure. Renvoie (sheets, cells, added, refmap).

    ``added`` : {(feuille, ligne): id de l'opération} pour les lignes ajoutées ;
    ``refmap(ref)`` décale une référence « Feuille!A1 » du paramétrage.
    """
    sheets = [copy.deepcopy(s) for s in sheets]
    by_name = {s.name: s for s in sheets}
    cells = dict(cells)
    added: dict = {}
    applied: list = []
    for op in ops:
        sheet = op.get("sheet")
        info = by_name.get(sheet)
        if info is None:
            continue
        kind = op.get("op")
        if kind == "insert":
            after = int(op["after"])
            ref_cells = {c.col: c for (s, _), c in cells.items() if s == sheet and c.row == after}
            # 1. décalage des cellules et des formules
            new_cells = {}
            for (s, addr), c in cells.items():
                if s == sheet and c.row > after:
                    c = _move(c, c.row + 1)
                if c.formula:
                    f2 = shift_formula(c.formula, s, sheet, "insert", after)
                    if f2 != c.formula:
                        c = copy.copy(c) if c is cells.get((s, addr)) else c
                        c.formula = f2
                new_cells[(s, c.addr)] = c
            cells = new_cells
            # 2. nouvelle ligne recopiée de la ligne de référence
            new_row = after + 1
            texts = {int(k): v for k, v in (op.get("texts") or {}).items()}
            for col, rc in ref_cells.items():
                n = _move(rc, new_row)
                n.critical = False
                if col in texts:
                    n.formula, n.value, n.is_input = None, texts[col], False
                elif rc.formula:
                    if op.get("kind", "ligne") == "ligne" and _has_ref(rc.formula) \
                            and _row_refs_only_self(rc.formula, sheet, after):
                        f0 = shift_formula(rc.formula, sheet, sheet, "insert", after)
                        n.formula, n.value = _translate_row(f0, sheet, after), None
                    else:
                        n.formula, n.value, n.is_input = None, None, True
                elif isinstance(rc.value, (int, float)) and not isinstance(rc.value, bool):
                    n.value, n.is_input = None, True
                elif isinstance(rc.value, str):
                    n.value = None if col == 1 or (notes_cols and col in notes_cols.get(sheet, ())) else rc.value
                    n.is_input = False
                else:
                    n.value = None
                cells[(sheet, n.addr)] = n
            for col, txt in texts.items():
                if col not in ref_cells and txt:
                    cells[(sheet, f"{get_column_letter(col)}{new_row}")] = CellInfo(sheet, f"{get_column_letter(col)}{new_row}",
                                                                                   new_row, col, value=txt)
            # 3. métadonnées de l'onglet
            info.roles = {(r + 1 if r > after else r): v for r, v in info.roles.items()}
            info.roles[new_row] = "ligne"
            info.hidden_rows = _shift_rows_set(info.hidden_rows, "insert", after)
            info.merged = [(r1 + (r1 > after), c1, r2 + (r2 > after), c2) for (r1, c1, r2, c2) in info.merged]
            info.max_row += 1
            added = {(s, (r + 1 if s == sheet and r > after else r)): i for (s, r), i in added.items()}
            added[(sheet, new_row)] = op.get("id")
        elif kind == "delete":
            row = int(op["row"])
            if (sheet, row) not in added:
                continue  # seules les lignes ajoutées peuvent être supprimées
            new_cells = {}
            for (s, addr), c in cells.items():
                if s == sheet and c.row == row:
                    continue
                if s == sheet and c.row > row:
                    c = _move(c, c.row - 1)
                if c.formula:
                    f2 = shift_formula(c.formula, s, sheet, "delete", row)
                    if f2 != c.formula:
                        c = copy.copy(c) if c is cells.get((s, addr)) else c
                        c.formula = f2
                new_cells[(s, c.addr)] = c
            cells = new_cells
            info.roles = {(r - 1 if r > row else r): v for r, v in info.roles.items() if r != row}
            info.hidden_rows = _shift_rows_set(info.hidden_rows, "delete", row)
            info.merged = [(r1 - (r1 > row), c1, r2 - (r2 > row), c2) for (r1, c1, r2, c2) in info.merged
                           if not (r1 == r2 == row)]
            info.max_row -= 1
            added = {(s, (r - 1 if s == sheet and r > row else r)): i for (s, r), i in added.items()
                     if not (s == sheet and r == row)}
        else:
            continue
        applied.append((sheet, kind, int(op.get("after", op.get("row", 0)))))

    def refmap(ref: str) -> str:
        for sheet, kind, row in applied:
            ref = shift_config_ref(ref, sheet, kind, row)
        return ref

    return sheets, cells, added, refmap


def _has_ref(formula: str) -> bool:
    try:
        return any(t.type == "OPERAND" and t.subtype == "RANGE" for t in Tokenizer(formula).items)
    except Exception:
        return False


def shift_address(addr: str, op: str, row: int):
    """Décale une adresse simple (« C52 ») ; ``None`` si la cellule disparaît."""
    return shift_rows_in_ref(addr, op, row)
