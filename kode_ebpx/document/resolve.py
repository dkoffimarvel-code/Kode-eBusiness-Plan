"""Résolution des références d'un document : valeurs, tableaux, graphiques, indicateurs."""
from __future__ import annotations

import re

from ..engine.formula import XLError, expand_range, split_ref
from .markup import inline_runs

NBSP = " "
MINUS = "−"
REF_RE = re.compile(r"^(?:'[^']+'|[^\s!|=@]+)!\$?[A-Za-z]{1,3}\$?\d+(?::\$?[A-Za-z]{1,3}\$?\d+)?(?:@[\w\-]+)?$")
SUM_RE = re.compile(r"\s+([+\-−×*/÷])\s+")
_OPS = ("+", "-", "−", "×", "*", "/", "÷")


def _group(ip: str) -> str:
    out = []
    while len(ip) > 3:
        out.insert(0, ip[-3:])
        ip = ip[:-3]
    out.insert(0, ip)
    return NBSP.join(out)


def fmt_number(v, fmt: str | None = None, div: float | None = None) -> str:
    """Nombre à la française : « 41 538 », « −30 123 », « 38,3 % », « 2,30 »."""
    if v is None or v == "":
        return ""
    if isinstance(v, XLError):
        return v.code
    if isinstance(v, bool):
        return "VRAI" if v else "FAUX"
    if not isinstance(v, (int, float)):
        return str(v)
    fmt = (fmt or "0").replace(" ", "").replace(".", ",")
    pct = fmt.endswith("%")
    if pct:
        fmt = fmt[:-1] or "0"
    x = float(v)
    if div:
        x = x / div
    if pct:
        x *= 100
    decimals = len(fmt.split(",", 1)[1]) if "," in fmt else 0
    s = f"{abs(x):.{decimals}f}"
    if float(s) == 0:
        neg = False
    else:
        neg = x < 0
    ip, _, dp = s.partition(".")
    txt = _group(ip) + ("," + dp if dp else "")
    if pct:
        txt += NBSP + "%"
    return (MINUS if neg else "") + txt


def parse_inline_value(token: str):
    """« =Feuille!C60 ÷1000 0,0 » -> (réf, diviseur, format)."""
    parts = token.lstrip("=").split()
    ref = parts[0] if parts else ""
    div, fmt = None, None
    i = 1
    # nom de feuille avec espaces : 'Charges fixes'!C5
    while ref.startswith("'") and ref.count("'") < 2 and i < len(parts):
        ref += " " + parts[i]
        i += 1
    for p in parts[i:]:
        if p.lower() in ("inv", "inverse", "1/x"):
            div = "inv"
        elif p[0] in "÷/" and len(p) > 1:
            try:
                div = float(p[1:].replace(",", "."))
            except ValueError:
                pass
        elif p[0] in "x×*" and len(p) > 1:
            try:
                div = 1 / float(p[1:].replace(",", "."))
            except (ValueError, ZeroDivisionError):
                pass
        else:
            fmt = p
    return ref, div, fmt


class Resolver:
    def __init__(self, values: dict, context: dict | None = None, evaluate=None):
        self.values = values
        self.context = context or {}
        self.errors: list[str] = []
        self.evaluate = evaluate  # (surcharges) -> valeurs : calcul d'un scénario
        self.scenarios: dict = {}
        self._scenario_values: dict = {}
        self._sheets = None

    def set_scenarios(self, blocks):
        for b in blocks:
            if b.kind != "scenario" or not b.text:
                continue
            over = {}
            for ref, vals in b.rows:
                sheet, addr = split_ref(ref, "")
                try:
                    grid = [c for row in expand_range(addr) for c in row]
                except XLError:
                    self.errors.append(f"Scénario {b.text} : référence invalide {ref}")
                    continue
                nums = [_expr(v) for v in vals]
                for i, c in enumerate(grid):
                    v = nums[i] if i < len(nums) else nums[-1]
                    if v is not None:
                        over[(sheet, c)] = v
            self.scenarios[b.text] = over

    def _values_for(self, scenario: str | None):
        if not scenario:
            return self.values
        scenario = scenario.lower()
        if scenario not in self._scenario_values:
            if scenario not in self.scenarios or self.evaluate is None:
                self.errors.append(f"Scénario inconnu : {scenario}")
                self._scenario_values[scenario] = {}
            else:
                self._scenario_values[scenario] = self.evaluate(self.scenarios[scenario])
        return self._scenario_values[scenario]

    # -- valeurs ---------------------------------------------------------
    def cells(self, ref: str) -> list:
        ref, _, scen = ref.strip().partition("@")
        values = self._values_for(scen.strip() or None)
        sheet, addr = split_ref(ref.strip(), "")
        if self._sheets is None:
            self._sheets = {k[0] for k in self.values if isinstance(k, tuple)}
        if self._sheets and sheet not in self._sheets:
            self.errors.append(f"Onglet inconnu : {sheet} (référence {ref.strip()})")
        try:
            grid = expand_range(addr)
        except XLError:
            self.errors.append(f"Référence invalide : {ref}")
            return []
        out = []
        for row in grid:
            for c in row:
                out.append(values.get((sheet, c)))
        return out

    def series(self, spec: str) -> list:
        """« A!C1:H1 + B!C1:H1 », « A!C1 × A!C2 », « A!B7 / A!B21 » : calcul terme à terme.

        La multiplication et la division sont prioritaires sur l'addition et la soustraction.
        """
        parts = SUM_RE.split(spec.strip())
        terms, cur = [], [None, []]  # [signe, [(op, valeurs)]]
        sign = 1
        op = None
        for p in parts:
            if p in ("+", "-", "−"):
                terms.append((sign, cur[1]))
                sign, cur, op = (1 if p == "+" else -1), [None, []], None
                continue
            if p in ("×", "*", "/", "÷"):
                op = p
                continue
            cur[1].append((op, self.cells(p)))
            op = None
        terms.append((sign, cur[1]))
        total = None
        for sign, factors in terms:
            if not factors:
                continue
            val = None
            for fop, vals in factors:
                val = vals if val is None else _combine(val, vals, fop)
            val = [(_n(v) * sign if _n(v) is not None else None) if sign != 1 else v for v in val]
            total = val if total is None else _combine(total, val, "+")
        return total or []

    def is_series(self, p: str) -> bool:
        parts = [x for x in SUM_RE.split(p.strip()) if x not in _OPS]
        return bool(parts) and all(REF_RE.match(x) for x in parts)

    def raw_token(self, token: str):
        ref, div, _ = parse_inline_value(token)
        v = self.value(ref) if REF_RE.match(ref) else None
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            return None
        if div == "inv":
            return 1 / v if v else None
        return v / div if div else v

    def value(self, ref: str):
        vals = self.cells(ref)
        return vals[0] if vals else None

    def resolve_token(self, token: str) -> str:
        if token.startswith("="):
            ref, div, fmt = parse_inline_value(token)
            if not REF_RE.match(ref):
                self.errors.append(f"Référence invalide : {{{{{token}}}}}")
                return "{{" + token + "}}"
            v = self.value(ref)
            if div == "inv":
                v = 1 / v if isinstance(v, (int, float)) and not isinstance(v, bool) and v else v
                div = None
            if fmt or div or (isinstance(v, (int, float)) and not isinstance(v, bool)):
                return fmt_number(v, fmt, div)
            return "" if v is None else str(v)
        return str(self.context.get(token, "{{" + token + "}}"))

    def runs(self, text: str):
        return inline_runs(text, self.resolve_token)

    def text(self, text: str) -> str:
        return "".join(r[0] for r in self.runs(text))

    # -- tableaux --------------------------------------------------------
    _FMT_RE = re.compile(r"^(?:[0#]+(?:,[0#]+)?%?|%)$")

    def cell_options(self, p: str):
        """« Feuille!B7 / Feuille!B21 0,0% » ou « Feuille!B7 ÷1000 » : format et échelle propres à la cellule."""
        words = p.strip().split()
        fmt, div = None, None
        while len(words) > 1:
            w = words[-1]
            if self._FMT_RE.match(w) and fmt is None:
                fmt = w
            elif w[0] in "÷" and len(w) > 1 and div is None and _num(w[1:]) is not None:
                div = _num(w[1:])
            else:
                break
            words.pop()
        rest = " ".join(words)
        if (fmt or div is not None) and self.is_series(rest):
            return rest, fmt, div
        return p, None, None

    def table(self, block) -> dict:
        o = block.opts
        tfmt = o.get("format", "0")
        div = _num(o.get("echelle"))
        header = None
        if o.get("colonnes"):
            header = []
            for p in o["colonnes"].split("|"):
                p = p.strip()
                if self.is_series(p):  # en-têtes lus dans le modèle (années…)
                    for v in self.series(p):
                        if isinstance(v, float) and v.is_integer():
                            v = int(v)
                        header.append("" if v is None else str(v))
                else:
                    header.append(p)
        rows = []
        for kind, parts in block.rows:
            if kind == "section":
                rows.append({"kind": "section", "cells": [{"runs": self.runs(parts[0]), "num": False}]})
                continue
            if kind == "entete":
                rows.append({"kind": "entete", "cells": [{"runs": self.runs(p), "num": False} for p in parts]})
                continue
            rfmt, rdiv, label = tfmt, div, None
            cells = []
            for idx, p in enumerate(parts):
                if "=" in p and re.match(r"^(format|échelle|echelle)\s*=", p):
                    k, v = p.split("=", 1)
                    if k.strip() == "format":
                        rfmt = v.strip()
                    else:
                        rdiv = _num(v)
                    continue
                cells.append(p)
            if rfmt.endswith("%") and rdiv == div:
                rdiv = None  # un pourcentage n'est pas mis à l'échelle du tableau
            out_cells = []
            for idx, p in enumerate(cells):
                p, cfmt, cdiv = self.cell_options(p)
                if self.is_series(p):
                    cf = cfmt or rfmt
                    cd = cdiv if cdiv is not None else (None if cfmt and cfmt.endswith("%") else rdiv)
                    vals = self.series(p)
                    any_num = any(isinstance(v, (int, float)) and not isinstance(v, bool) for v in vals)
                    for v in vals:
                        if v is None and any_num and len(vals) > 1:
                            v = 0
                        num = isinstance(v, (int, float)) and not isinstance(v, bool)
                        txt = fmt_number(v, cf, cd) if num else ("" if v is None else str(v))
                        out_cells.append({"runs": [(txt, False, False)], "num": num})
                else:
                    runs = self.runs(p)
                    txt = "".join(r[0] for r in runs).strip()
                    num = idx > 0 and bool(re.match(r"^[−\-+]?\d", txt))
                    out_cells.append({"runs": runs, "num": num})
            if kind == "sous" and out_cells:
                first = out_cells[0]
                first["runs"] = [("– ", False, False)] + first["runs"]
            rows.append({"kind": kind, "cells": out_cells})
        ncols = max([len(r["cells"]) for r in rows] + [len(header or [])] or [1])
        numeric_cols = set()
        for r in rows:
            if r["kind"] in ("ligne", "total", "gras", "sous"):
                for i, c in enumerate(r["cells"]):
                    if c["num"]:
                        numeric_cols.add(i)
        if o.get("style") == "texte":
            numeric_cols = set()
        widths = None
        if o.get("largeurs"):
            try:
                widths = [float(x.strip().replace(",", ".")) for x in o["largeurs"].split("|")]
            except ValueError:
                widths = None
        return {"header": [self.runs(h) for h in header] if header else None, "rows": rows, "ncols": ncols,
                "numeric": numeric_cols, "note": o.get("note"), "title": o.get("titre"), "widths": widths,
                "style": o.get("style", "")}

    # -- graphiques ------------------------------------------------------
    def chart(self, block) -> dict:
        o = block.opts
        div = _num(o.get("echelle"))
        cats = self._list(o.get("categories", ""))
        series = []
        for _, parts in block.rows:
            if not parts:
                continue
            label = self.text(parts[0])
            data, color = [], None
            for p in parts[1:]:
                if p.lower().startswith("couleur="):
                    color = p.split("=", 1)[1].strip()
                elif self.is_series(p):
                    data += [(_scaled(v, div)) for v in self.series(p)]
                else:
                    for x in p.split(";"):
                        x = x.strip()
                        if not x:
                            continue
                        if x.startswith("{{=") and x.endswith("}}"):
                            data.append(_scaled(self.raw_token(x[2:-2]), None))
                        else:
                            data.append(_scaled(_num(self.text(x)), None))
            series.append({"label": label, "data": data, "color": color})
        ref_line = None
        if o.get("repere"):
            val, _, lab = o["repere"].partition("|")
            ref_line = (_num(self.text(val.strip())), self.text(lab.strip()))
        axis = None
        if o.get("axe"):
            try:
                axis = [float(x.strip().replace(",", ".")) for x in o["axe"].split("|")]
            except ValueError:
                axis = None
        labels = o.get("etiquettes", "")
        return {
            "type": (o.get("type") or "courbe").lower(), "categories": [str(c) for c in cats], "series": series,
            "groups": [g.strip() for g in o.get("groupes", "").split("|") if g.strip()],
            "ref_line": ref_line, "axis": axis, "format": o.get("format", "0"),
            "labels": labels, "height": _num(o.get("hauteur")) or 260, "caption": self.runs(o.get("legende", "")),
            "estimate": int(_num(o.get("estimation")) or 0), "highlight": o.get("surligne", "").strip(),
        }

    def _list(self, spec: str) -> list:
        spec = spec.strip()
        if not spec:
            return []
        if REF_RE.match(spec):
            return ["" if v is None else (fmt_number(v, "0") if isinstance(v, float) else str(v))
                    for v in self.cells(spec)]
        return [self.text(x.strip()) for x in spec.split("|")]

    # -- indicateurs -----------------------------------------------------
    def kpis(self, block) -> list:
        cards = []
        for _, parts in block.rows:
            parts = parts + ["", "", ""]
            cards.append({"label": self.text(parts[0]), "value": self.text(parts[1]), "sub": self.runs(parts[2])})
        return cards

    def org(self, block) -> dict:
        head, dirs = None, []
        for kind, parts in block.rows:
            if kind == "tete":
                head = [self.text(p) for p in parts]
            elif kind == "direction":
                name = self.text(parts[0]) if parts else ""
                chief = self.text(parts[1]) if len(parts) > 1 else ""
                staff = [self.text(x.strip()) for x in (parts[2] if len(parts) > 2 else "").split(";") if x.strip()]
                dirs.append({"name": name, "chief": chief, "staff": staff})
        return {"head": head or ["DIRECTION GÉNÉRALE", ""], "dirs": dirs, "caption": self.runs(block.opts.get("legende", ""))}


def _n(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _combine(a: list, b: list, op: str) -> list:
    """Opération terme à terme ; une plage d'une seule cellule s'applique à toutes les autres."""
    n = max(len(a), len(b))
    if len(a) == 1:
        a = a * n
    if len(b) == 1:
        b = b * n
    out = []
    for i in range(n):
        x = _n(a[i]) if i < len(a) else None
        y = _n(b[i]) if i < len(b) else None
        if op == "+":
            out.append(None if x is None and y is None else (x or 0) + (y or 0))
        elif x is None or y is None:
            out.append(None)
        elif op in ("×", "*"):
            out.append(x * y)
        else:
            out.append(x / y if y else None)
    return out


def _num(x):
    if x is None:
        return None
    if isinstance(x, (int, float)):
        return float(x)
    s = str(x).strip().replace(NBSP, "").replace(" ", "").replace(MINUS, "-").replace(",", ".")
    if s.endswith("%"):
        try:
            return float(s[:-1]) / 100
        except ValueError:
            return None
    try:
        return float(s)
    except ValueError:
        return None


def _expr(v: str):
    """Valeur de scénario : nombre (« 0,57 », « 57 % ») ou quotient (« 1/1,18 »)."""
    v = (v or "").strip()
    if "/" in v:
        a, _, b = v.partition("/")
        na, nb = _num(a), _num(b)
        return na / nb if na is not None and nb else None
    return _num(v)


def _scaled(v, div):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return v / div if div else v
