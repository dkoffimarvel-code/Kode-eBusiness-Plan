import math

import openpyxl
import pytest

from kode_ebpx.engine.formula import XLError, compile_formula
from kode_ebpx.engine.workbook import TemplateModel, format_value
from kode_ebpx.presets import build_generic_workbook

from .conftest import CAOUTCHOUC


def ev(formula, cells=None, sheet="S"):
    cells = cells or {}
    f = compile_formula(formula, sheet)

    def get(s, a):
        v = cells.get((s, a))
        if isinstance(v, XLError):
            raise v
        return v

    try:
        return f(get)
    except XLError as e:
        return e.code


@pytest.mark.parametrize("formula,expected", [
    ("=1+2*3", 7),
    ("=-2^2", 4),
    ("=2^3^2", 64),
    ("=10/4", 2.5),
    ("=1/0", "#DIV/0!"),
    ("=IFERROR(1/0,7)", 7),
    ("=IF(1>2,\"a\",\"b\")", "b"),
    ("=\"a\"&1+1", "a2"),
    ("=ROUNDUP(2.01,0)", 3),
    ("=ROUNDUP(-2.01,0)", -3),
    ("=ROUND(2.5,0)", 3),
    ("=MAX(1,5,3)", 5),
    ("=MIN(4,2)", 2),
    ("=50%", 0.5),
    ("=AVERAGE(2,4)", 3),
    ("=FOO(1)", "#NAME?"),
])
def test_formulas(formula, expected):
    assert ev(formula) == expected


def test_ranges_and_lookup():
    cells = {("S", "A1"): 1, ("S", "A2"): 2, ("S", "A3"): 3, ("T", "B1"): "x", ("T", "B2"): "y"}
    assert ev("=SUM(A1:A3)", cells) == 6
    assert ev("=COUNTIF(A1:A3,\">1\")", cells) == 2
    assert ev("=INDEX(A1:A3,MATCH(\"y\",T!B1:B2,0)+1)", cells) == 3
    assert ev("=SUM('S'!A1:A2)", cells) == 3


def test_irr():
    assert math.isclose(ev("=IRR(A1:A3)", {("S", "A1"): -100, ("S", "A2"): 60, ("S", "A3"): 60}),
                        0.130662, rel_tol=1e-4)


def test_format_value():
    assert format_value(1234567.4, "#,##0") == "1 234 567"
    assert format_value(0.153, "0.0%") == "15,3 %"
    assert format_value(-5, "#,##0;\\(#,##0\\);\\-") == "(5)"
    assert format_value(0, "#,##0;\\(#,##0\\);\\-") == "-"


def test_generic_model_evaluates_without_errors():
    m = TemplateModel.from_xlsx(build_generic_workbook())
    vals = m.evaluate()
    errors = [k for k in m.formulas if isinstance(vals[k], XLError)]
    assert not errors
    assert vals[("Résultat", "C5")] == 12000
    assert isinstance(vals[("Trésorerie", "C15")], float)


@pytest.mark.skipif(not CAOUTCHOUC.is_file(), reason="modèle caoutchouc non présent (fichier confidentiel)")
def test_caoutchouc_matches_excel():
    """Toutes les formules du modèle recalculées par l'ERP = valeurs calculées par Excel."""
    m = TemplateModel.from_xlsx(CAOUTCHOUC.read_bytes())
    vals = m.evaluate()
    cached = openpyxl.load_workbook(CAOUTCHOUC, data_only=True)
    bad = []
    for (s, a) in m.formulas:
        exp, got = cached[s][a].value, vals[(s, a)]
        got = got.code if isinstance(got, XLError) else got
        if isinstance(exp, (int, float)) and isinstance(got, (int, float)):
            ok = math.isclose(exp, got, rel_tol=1e-7, abs_tol=1e-6)
        else:
            ok = exp == got or (exp in (None, 0, "") and got in (None, 0, ""))
        if not ok:
            bad.append((s, a, exp, got))
    assert not bad, bad[:10]
    # une hypothèse modifiée se propage jusqu'à la VAN
    van0 = vals[("Trésorerie", "C60")]
    vals2 = m.evaluate({("Hypothèses", "C17"): 2600})
    assert vals2[("Hypothèses", "D17")] == 2600 or vals2[("Hypothèses", "D17")] == 2300
    assert vals2[("Trésorerie", "C60")] != van0
