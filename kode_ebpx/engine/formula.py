"""Moteur de formules Excel minimal, sans dépendance externe.

Les formules d'un modèle de business plan sont analysées une seule fois
(openpyxl.Tokenizer -> arbre syntaxique -> fermetures Python) puis
évaluées autant de fois que nécessaire avec les valeurs saisies par
l'utilisateur.

Fonctions prises en charge : voir ``FUNCTIONS`` plus bas. Une fonction
inconnue produit l'erreur ``#NAME?`` dans la cellule, sans bloquer le
reste du calcul.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

from openpyxl.formula import Tokenizer
from openpyxl.formula.tokenizer import Token
from openpyxl.utils.cell import column_index_from_string, get_column_letter


# --------------------------------------------------------------------------
# Erreurs Excel
# --------------------------------------------------------------------------
class XLError(Exception):
    """Erreur Excel (#DIV/0!, #VALUE!, #N/A, #NAME?, #REF!, #NUM!)."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code

    def __repr__(self):  # pragma: no cover - debug
        return f"XLError({self.code})"

    def __eq__(self, other):
        return isinstance(other, XLError) and other.code == self.code

    def __hash__(self):
        return hash(self.code)


DIV0 = "#DIV/0!"
VALUE = "#VALUE!"
NA = "#N/A"
NAME = "#NAME?"
NUM = "#NUM!"
REF = "#REF!"
CIRC = "#CIRC!"


# --------------------------------------------------------------------------
# Références
# --------------------------------------------------------------------------
_CELL_RE = re.compile(r"^\$?([A-Za-z]{1,3})\$?(\d+)$")


def split_ref(ref: str, current_sheet: str) -> tuple[str, str]:
    """'Feuille'!A1:B2 -> ('Feuille', 'A1:B2')."""
    if "!" in ref:
        sheet, addr = ref.rsplit("!", 1)
        if sheet.startswith("'") and sheet.endswith("'"):
            sheet = sheet[1:-1].replace("''", "'")
    else:
        sheet, addr = current_sheet, ref
    return sheet, addr.replace("$", "").upper()


def parse_cell(addr: str) -> tuple[int, int]:
    m = _CELL_RE.match(addr)
    if not m:
        raise XLError(REF)
    return column_index_from_string(m.group(1).upper()), int(m.group(2))


def cell_name(col: int, row: int) -> str:
    return f"{get_column_letter(col)}{row}"


def expand_range(addr: str) -> list[list[str]]:
    """'A1:B2' -> [['A1','B1'],['A2','B2']] (lignes x colonnes)."""
    if ":" not in addr:
        parse_cell(addr)
        return [[addr]]
    a, b = addr.split(":", 1)
    c1, r1 = parse_cell(a)
    c2, r2 = parse_cell(b)
    c1, c2 = sorted((c1, c2))
    r1, r2 = sorted((r1, r2))
    return [[cell_name(c, r) for c in range(c1, c2 + 1)] for r in range(r1, r2 + 1)]


@dataclass
class Range:
    """Plage de cellules évaluée : tableau 2D de valeurs."""

    rows: list

    def flat(self):
        for row in self.rows:
            yield from row

    @property
    def shape(self):
        return len(self.rows), (len(self.rows[0]) if self.rows else 0)


# --------------------------------------------------------------------------
# Conversions
# --------------------------------------------------------------------------
def scalar(v):
    if isinstance(v, Range):
        if v.shape == (1, 1):
            return v.rows[0][0]
        raise XLError(VALUE)
    return v


def to_number(v):
    v = scalar(v)
    if v is None:
        return 0
    if isinstance(v, bool):
        return 1 if v else 0
    if isinstance(v, (int, float)):
        return v
    if isinstance(v, str):
        s = v.strip().replace(" ", "").replace(" ", "")
        if s == "":
            raise XLError(VALUE)
        try:
            if s.endswith("%"):
                return float(s[:-1].replace(",", ".")) / 100
            return float(s.replace(",", "."))
        except ValueError:
            raise XLError(VALUE) from None
    raise XLError(VALUE)


def to_bool(v):
    v = scalar(v)
    if v is None:
        return False
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return v != 0
    if isinstance(v, str):
        if v.upper() == "TRUE" or v.upper() == "VRAI":
            return True
        if v.upper() == "FALSE" or v.upper() == "FAUX":
            return False
    raise XLError(VALUE)


def to_text(v):
    v = scalar(v)
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def _type_rank(v):
    if isinstance(v, bool):
        return 2
    if isinstance(v, str):
        return 1
    return 0


def compare(a, b, op):
    a, b = scalar(a), scalar(b)
    if a is None:
        a = "" if isinstance(b, str) else (False if isinstance(b, bool) else 0)
    if b is None:
        b = "" if isinstance(a, str) else (False if isinstance(a, bool) else 0)
    ra, rb = _type_rank(a), _type_rank(b)
    if ra != rb:
        a, b = ra, rb
    elif isinstance(a, str):
        a, b = a.lower(), b.lower()
    if op == "=":
        return a == b
    if op == "<>":
        return a != b
    if op == "<":
        return a < b
    if op == ">":
        return a > b
    if op == "<=":
        return a <= b
    if op == ">=":
        return a >= b
    raise XLError(VALUE)


def _check(x):
    if isinstance(x, float) and (math.isnan(x) or math.isinf(x)):
        raise XLError(NUM)
    return x


def binop(op, a, b):
    if op == "&":
        return to_text(a) + to_text(b)
    if op in ("=", "<>", "<", ">", "<=", ">="):
        return compare(a, b, op)
    x, y = to_number(a), to_number(b)
    if op == "+":
        return x + y
    if op == "-":
        return x - y
    if op == "*":
        return x * y
    if op == "/":
        if y == 0:
            raise XLError(DIV0)
        return x / y
    if op == "^":
        try:
            return _check(float(x) ** y)
        except (OverflowError, ZeroDivisionError, ValueError):
            raise XLError(NUM) from None
    raise XLError(VALUE)


# --------------------------------------------------------------------------
# Fonctions
# --------------------------------------------------------------------------
def _numbers(args, strict_scalars=True):
    """Valeurs numériques des arguments, à la manière de SUM/MIN/MAX."""
    for a in args:
        if isinstance(a, Range):
            for v in a.flat():
                if isinstance(v, bool) or v is None or isinstance(v, str):
                    continue
                yield v
        else:
            if a is None:
                continue
            yield to_number(a) if strict_scalars else a


def f_sum(*args):
    return sum(_numbers(args))


def f_max(*args):
    vals = list(_numbers(args))
    return max(vals) if vals else 0


def f_min(*args):
    vals = list(_numbers(args))
    return min(vals) if vals else 0


def f_average(*args):
    vals = list(_numbers(args))
    if not vals:
        raise XLError(DIV0)
    return sum(vals) / len(vals)


def f_count(*args):
    n = 0
    for a in args:
        if isinstance(a, Range):
            n += sum(1 for v in a.flat() if isinstance(v, (int, float)) and not isinstance(v, bool))
        elif isinstance(a, (int, float)) and not isinstance(a, bool):
            n += 1
    return n


def f_counta(*args):
    n = 0
    for a in args:
        if isinstance(a, Range):
            n += sum(1 for v in a.flat() if v not in (None, ""))
        elif a is not None:
            n += 1
    return n


def _round_digits(x, digits, mode):
    x, digits = to_number(x), int(to_number(digits))
    factor = 10 ** digits
    v = abs(x) * factor
    v = round(v, 9)  # neutralise les erreurs de représentation binaire
    if mode == "up":
        r = math.ceil(v)
    elif mode == "down":
        r = math.floor(v)
    else:
        r = math.floor(v + 0.5)
    r = r / factor
    return -r if x < 0 else r


def f_round(x, digits=0):
    return _round_digits(x, digits, "half")


def f_roundup(x, digits=0):
    return _round_digits(x, digits, "up")


def f_rounddown(x, digits=0):
    return _round_digits(x, digits, "down")


def f_int(x):
    return math.floor(to_number(x))


def f_abs(x):
    return abs(to_number(x))


def f_mod(x, y):
    x, y = to_number(x), to_number(y)
    if y == 0:
        raise XLError(DIV0)
    return x - y * math.floor(x / y)


def f_power(x, y):
    return binop("^", x, y)


def f_sqrt(x):
    x = to_number(x)
    if x < 0:
        raise XLError(NUM)
    return math.sqrt(x)


def f_ln(x):
    x = to_number(x)
    if x <= 0:
        raise XLError(NUM)
    return math.log(x)


def f_exp(x):
    return _check(math.exp(to_number(x)))


def f_and(*args):
    vals = [to_bool(v) for a in args for v in (a.flat() if isinstance(a, Range) else [a]) if v is not None]
    return all(vals)


def f_or(*args):
    vals = [to_bool(v) for a in args for v in (a.flat() if isinstance(a, Range) else [a]) if v is not None]
    return any(vals)


def f_not(x):
    return not to_bool(x)


def f_npv(rate, *args):
    rate = to_number(rate)
    vals = list(_numbers(args))
    return sum(v / (1 + rate) ** (i + 1) for i, v in enumerate(vals))


def f_irr(values, guess=0.1):
    flows = list(_numbers([values]))
    if not flows or not (any(v > 0 for v in flows) and any(v < 0 for v in flows)):
        raise XLError(NUM)

    def npv(r):
        return sum(v / (1 + r) ** i for i, v in enumerate(flows))

    def dnpv(r):
        return sum(-i * v / (1 + r) ** (i + 1) for i, v in enumerate(flows))

    r = to_number(guess)
    for _ in range(100):
        try:
            f, d = npv(r), dnpv(r)
        except (ZeroDivisionError, OverflowError):
            break
        if d == 0:
            break
        nr = r - f / d
        if nr <= -1:
            nr = (r - 1) / 2
        if abs(nr - r) < 1e-12:
            return nr
        r = nr
    # Repli : dichotomie sur ]-0,99 ; 10]
    lo, hi = -0.99, 10.0
    try:
        flo, fhi = npv(lo), npv(hi)
    except (ZeroDivisionError, OverflowError):
        raise XLError(NUM) from None
    if flo * fhi > 0:
        raise XLError(NUM)
    for _ in range(300):
        mid = (lo + hi) / 2
        fm = npv(mid)
        if abs(fm) < 1e-9:
            return mid
        if flo * fm < 0:
            hi = mid
        else:
            lo, flo = mid, fm
    return (lo + hi) / 2


def f_pmt(rate, nper, pv, fv=0, typ=0):
    rate, nper, pv, fv, typ = (to_number(x) for x in (rate, nper, pv, fv, typ))
    if nper == 0:
        raise XLError(NUM)
    if rate == 0:
        return -(pv + fv) / nper
    f = (1 + rate) ** nper
    return -(rate * (pv * f + fv)) / ((1 + rate * typ) * (f - 1))


def _criteria(crit):
    crit = scalar(crit)
    if isinstance(crit, str):
        m = re.match(r"^(<=|>=|<>|<|>|=)?(.*)$", crit, re.S)
        op, rest = m.group(1) or "=", m.group(2)
        try:
            target = float(rest.replace(",", "."))
        except ValueError:
            target = rest
            if op == "=" and ("*" in rest or "?" in rest):
                pattern = re.compile(
                    "^" + re.escape(rest).replace(r"\*", ".*").replace(r"\?", ".") + "$", re.I | re.S
                )
                return lambda v: isinstance(v, str) and bool(pattern.match(v))
    else:
        op, target = "=", crit

    def test(v):
        if v is None:
            v = "" if isinstance(target, str) else None
            if v is None:
                return False
        if isinstance(target, str) != isinstance(v, str) and op in ("=", "<>"):
            return op == "<>"
        if isinstance(target, str) != isinstance(v, str):
            return False
        try:
            return compare(v, target, op)
        except XLError:
            return False

    return test


def f_countif(rng, crit):
    if not isinstance(rng, Range):
        rng = Range([[rng]])
    test = _criteria(crit)
    return sum(1 for v in rng.flat() if test(v))


def f_sumif(rng, crit, sum_rng=None):
    if not isinstance(rng, Range):
        rng = Range([[rng]])
    sum_rng = sum_rng if isinstance(sum_rng, Range) else rng
    test = _criteria(crit)
    total = 0
    for v, s in zip(rng.flat(), sum_rng.flat()):
        if test(v) and isinstance(s, (int, float)) and not isinstance(s, bool):
            total += s
    return total


def f_sumproduct(*ranges):
    arrs = [list(r.flat()) if isinstance(r, Range) else [r] for r in ranges]
    n = len(arrs[0])
    if any(len(a) != n for a in arrs):
        raise XLError(VALUE)
    total = 0
    for i in range(n):
        p = 1
        for a in arrs:
            v = a[i]
            p *= v if isinstance(v, (int, float)) and not isinstance(v, bool) else 0
        total += p
    return total


def f_index(rng, row, col=None):
    if not isinstance(rng, Range):
        rng = Range([[rng]])
    nrows, ncols = rng.shape
    row = int(to_number(row))
    col = int(to_number(col)) if col is not None else None
    if col is None:
        if nrows == 1:
            row, col = 1, row
        else:
            col = 1
    if row == 0 or col == 0:
        raise XLError(VALUE)
    if not (1 <= row <= nrows and 1 <= col <= ncols):
        raise XLError(REF)
    return rng.rows[row - 1][col - 1]


def f_match(value, rng, match_type=1):
    value = scalar(value)
    vals = list(rng.flat()) if isinstance(rng, Range) else [rng]
    mt = int(to_number(match_type))
    if mt == 0:
        for i, v in enumerate(vals):
            try:
                if v is not None and compare(v, value, "="):
                    return i + 1
            except XLError:
                continue
        raise XLError(NA)
    best = None
    for i, v in enumerate(vals):
        if v is None:
            continue
        try:
            if (mt > 0 and compare(v, value, "<=")) or (mt < 0 and compare(v, value, ">=")):
                best = i + 1
            else:
                break
        except XLError:
            continue
    if best is None:
        raise XLError(NA)
    return best


def f_vlookup(value, rng, col, approx=True):
    col = int(to_number(col))
    first = Range([[r[0]] for r in rng.rows])
    i = f_match(value, first, 1 if to_bool(approx) else 0)
    return rng.rows[i - 1][col - 1]


def f_hlookup(value, rng, row, approx=True):
    row = int(to_number(row))
    first = Range([rng.rows[0]])
    i = f_match(value, first, 1 if to_bool(approx) else 0)
    return rng.rows[row - 1][i - 1]


def f_concat(*args):
    out = []
    for a in args:
        if isinstance(a, Range):
            out.extend(to_text(v) for v in a.flat())
        else:
            out.append(to_text(a))
    return "".join(out)


def f_iserror(v):
    return False  # les erreurs sont interceptées par le compilateur (voir LAZY)


FUNCTIONS = {
    "SUM": f_sum,
    "MAX": f_max,
    "MIN": f_min,
    "AVERAGE": f_average,
    "COUNT": f_count,
    "COUNTA": f_counta,
    "ROUND": f_round,
    "ROUNDUP": f_roundup,
    "ROUNDDOWN": f_rounddown,
    "INT": f_int,
    "ABS": f_abs,
    "MOD": f_mod,
    "POWER": f_power,
    "SQRT": f_sqrt,
    "LN": f_ln,
    "EXP": f_exp,
    "AND": f_and,
    "OR": f_or,
    "NOT": f_not,
    "NPV": f_npv,
    "IRR": f_irr,
    "PMT": f_pmt,
    "COUNTIF": f_countif,
    "SUMIF": f_sumif,
    "SUMPRODUCT": f_sumproduct,
    "INDEX": f_index,
    "MATCH": f_match,
    "VLOOKUP": f_vlookup,
    "HLOOKUP": f_hlookup,
    "CONCATENATE": f_concat,
    "CONCAT": f_concat,
}

# Fonctions à évaluation paresseuse (gèrent elles-mêmes leurs arguments)
LAZY = {"IF", "IFERROR", "ISERROR", "IFNA"}


# --------------------------------------------------------------------------
# Analyse syntaxique
# --------------------------------------------------------------------------
_INFIX_PREC = {
    "=": 1, "<>": 1, "<": 1, ">": 1, "<=": 1, ">=": 1,
    "&": 2,
    "+": 3, "-": 3,
    "*": 4, "/": 4,
    "^": 5,
}
_PREFIX_PREC = 6
_POSTFIX_PREC = 7


class _Parser:
    def __init__(self, formula: str, sheet: str):
        self.sheet = sheet
        self.toks = [t for t in Tokenizer(formula).items if t.type != Token.WSPACE]
        self.i = 0
        self.refs: set[tuple[str, str]] = set()

    def peek(self):
        return self.toks[self.i] if self.i < len(self.toks) else None

    def next(self):
        t = self.peek()
        self.i += 1
        return t

    def parse(self):
        node = self.expr(0)
        if self.peek() is not None:
            raise XLError(VALUE)
        return node

    def expr(self, min_prec):
        left = self.unary()
        while True:
            t = self.peek()
            if t is None:
                break
            if t.type == Token.OP_POST:
                self.next()
                left = ("pct", left)
                continue
            if t.type != Token.OP_IN or t.value not in _INFIX_PREC:
                break
            prec = _INFIX_PREC[t.value]
            if prec < min_prec:
                break
            self.next()
            # '^' associatif à gauche dans Excel
            right = self.expr(prec + 1)
            left = ("bin", t.value, left, right)
        return left

    def unary(self):
        t = self.peek()
        if t is not None and t.type == Token.OP_PRE:
            self.next()
            operand = self.unary_operand()
            return ("neg", operand) if t.value == "-" else operand
        return self.primary()

    def unary_operand(self):
        # la négation lie plus fort que '^' dans Excel : -2^2 = 4
        node = self.unary()
        while self.peek() is not None and self.peek().type == Token.OP_POST:
            self.next()
            node = ("pct", node)
        return node

    def primary(self):
        t = self.next()
        if t is None:
            raise XLError(VALUE)
        if t.type == Token.OPERAND:
            if t.subtype == Token.NUMBER:
                v = float(t.value)
                return ("const", int(v) if v.is_integer() and "." not in t.value and "E" not in t.value.upper() else v)
            if t.subtype == Token.TEXT:
                return ("const", t.value[1:-1].replace('""', '"'))
            if t.subtype == Token.LOGICAL:
                return ("const", t.value.upper() == "TRUE")
            if t.subtype == Token.ERROR:
                return ("err", t.value)
            if t.subtype == Token.RANGE:
                sheet, addr = split_ref(t.value, self.sheet)
                try:
                    cells = expand_range(addr)
                except XLError:
                    return ("err", NAME)  # nom défini non pris en charge
                for row in cells:
                    for c in row:
                        self.refs.add((sheet, c))
                if ":" in addr:
                    return ("range", sheet, cells)
                return ("ref", sheet, addr)
        if t.type == Token.FUNC and t.subtype == Token.OPEN:
            name = t.value[:-1].upper()
            if name.startswith("_XLFN."):
                name = name[6:]
            args = []
            if self.peek() is not None and self.peek().type == Token.FUNC and self.peek().subtype == Token.CLOSE:
                self.next()
                return ("func", name, args)
            while True:
                nt = self.peek()
                if nt is not None and nt.type == Token.SEP and nt.subtype == Token.ARG:
                    args.append(("const", None))  # argument omis
                    self.next()
                    continue
                args.append(self.expr(0))
                nt = self.next()
                if nt is None:
                    raise XLError(VALUE)
                if nt.type == Token.SEP and nt.subtype == Token.ARG:
                    continue
                if nt.type == Token.FUNC and nt.subtype == Token.CLOSE:
                    break
                raise XLError(VALUE)
            return ("func", name, args)
        if t.type == Token.PAREN and t.subtype == Token.OPEN:
            node = self.expr(0)
            close = self.next()
            if close is None or close.type != Token.PAREN:
                raise XLError(VALUE)
            return node
        raise XLError(VALUE)


# --------------------------------------------------------------------------
# Compilation en fermetures
# --------------------------------------------------------------------------
def _compile(node):
    kind = node[0]
    if kind == "const":
        v = node[1]
        return lambda get: v
    if kind == "err":
        code = node[1]

        def _err(get):
            raise XLError(code)

        return _err
    if kind == "ref":
        sheet, addr = node[1], node[2]
        return lambda get: get(sheet, addr)
    if kind == "range":
        sheet, cells = node[1], node[2]
        return lambda get: Range([[get(sheet, c) for c in row] for row in cells])
    if kind == "neg":
        inner = _compile(node[1])
        return lambda get: -to_number(inner(get))
    if kind == "pct":
        inner = _compile(node[1])
        return lambda get: to_number(inner(get)) / 100
    if kind == "bin":
        op, a, b = node[1], _compile(node[2]), _compile(node[3])
        return lambda get: binop(op, a(get), b(get))
    if kind == "func":
        name, args = node[1], [_compile(a) for a in node[2]]
        if name == "IF":
            cond = args[0]
            then = args[1] if len(args) > 1 else (lambda get: True)
            other = args[2] if len(args) > 2 else (lambda get: False)
            return lambda get: scalar(then(get)) if to_bool(cond(get)) else scalar(other(get))
        if name in ("IFERROR", "IFNA"):
            val, alt = args[0], args[1]
            only_na = name == "IFNA"

            def _iferror(get):
                try:
                    return scalar(val(get))
                except XLError as e:
                    if only_na and e.code != NA:
                        raise
                    return scalar(alt(get))

            return _iferror
        if name == "ISERROR":
            val = args[0]

            def _iserror(get):
                try:
                    scalar(val(get))
                    return False
                except XLError:
                    return True

            return _iserror
        fn = FUNCTIONS.get(name)
        if fn is None:

            def _unknown(get):
                raise XLError(NAME)

            return _unknown

        def _call(get):
            try:
                return fn(*[a(get) for a in args])
            except TypeError:
                raise XLError(VALUE) from None

        return _call
    raise XLError(VALUE)


@dataclass
class CompiledFormula:
    text: str
    refs: set
    fn: object

    def __call__(self, get):
        return scalar(self.fn(get))


def compile_formula(formula: str, sheet: str) -> CompiledFormula:
    """Compile ``=...`` pour la feuille ``sheet``."""
    try:
        p = _Parser(formula, sheet)
        tree = p.parse()
        return CompiledFormula(formula, p.refs, _compile(tree))
    except XLError as e:
        code = e.code

        def _bad(get):
            raise XLError(code)

        return CompiledFormula(formula, set(), _bad)
    except Exception:  # formule non analysable

        def _bad(get):
            raise XLError(NAME)

        return CompiledFormula(formula, set(), _bad)
