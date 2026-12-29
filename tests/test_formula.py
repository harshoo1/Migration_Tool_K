import pytest

from migrator import formula as F
from migrator.fields import Fields
from migrator.model import Column, DataSource, Parameter, Workbook
from migrator.to_dax import ToDax, Unsupported


class Names:
    def table(self, ds, home=""): return "T"
    def column(self, ds, name): return f"'T'[{name}]"
    def measure_for(self, ds, name): return f"[{name}]"
    def param_measure(self, name): return f"[{name} value]"


def dax(text, agg=False):
    cols = {n: Column(n, n, t) for n, t in
            dict(s="string", s2="string", i="integer", r="real", d="date", b="boolean").items()}
    cols["pick"] = Column("pick", "pick", "string", formula="IF [Parameters].[P]=[s] THEN [s] END", calc_class="tableau")
    wb = Workbook("w", "", None, {"D": DataSource("D", "T", cols)}, {"P": Parameter("P", "P", "string", "x")}, [], [], [])
    t = ToDax(Fields(wb), Names(), "D")
    return t.wrap(t.value(F.parse(text), agg))


@pytest.mark.parametrize("text,agg,expected", [
    ("SUM([r])*100", True, "(VAR _v1 = SUM('T'[r]) RETURN IF(ISBLANK(_v1), BLANK(), (_v1 * 100)))"),
    ("[s] = 'a'", False, "IF(EXACT('T'[s], \"a\"), TRUE(), IF((NOT ISBLANK('T'[s]) && NOT EXACT('T'[s], \"a\")), FALSE()))"),
    ("ZN([r])", False, "COALESCE('T'[r], 0)"),
    ("AVG([r])", True, "AVERAGE('T'[r])"),
    ("SUM([r]*2)", True, "SUMX('T', (VAR _v1 = 'T'[r] RETURN IF(ISBLANK(_v1), BLANK(), (_v1 * 2))))"),
    ("{FIXED [s]: SUM([r])}", False, "CALCULATE(SUM('T'[r]), ALLEXCEPT('T', 'T'[s]))"),
    ("DATEPART('year',[d])", False, "(VAR _v1 = 'T'[d] RETURN IF(ISBLANK(_v1), BLANK(), YEAR(_v1)))"),
])
def test_known_translations(text, agg, expected):
    assert dax(text, agg) == expected


def test_nullif_is_an_if():
    assert F.parse("NULLIF([a], 0)") == F.parse("IF [a] = 0 THEN NULL ELSE [a] END")


def test_null_is_never_less_than_a_number():
    assert "NOT ISBLANK('T'[r]) && 'T'[r] < 5" in dax("IF [r] < 5 THEN 1 END")


def test_not_keeps_null_out():
    assert "NOT ISBLANK('T'[r]) && 'T'[r] >= 5" in dax("IF NOT ([r] < 5) THEN 1 END")


def test_comments_quotes_and_newlines():
    out = dax("// note\n'it''s' + \"\r\n\" + [s] /* x */")
    assert '"it\'s"' in out and "UNICHAR(10)" in out


def test_parameter_is_read_once_outside_the_row_loop():
    out = dax("COUNT([pick])", True)
    assert out.startswith("VAR _p1 = [P value]\nRETURN") and out.count("[P value]") == 1


@pytest.mark.parametrize("text", [
    "RUNNING_SUM(SUM([r]))", "WINDOW_AVG(SUM([r]))", "REGEXP_MATCH([s],'a')",
    "{INCLUDE [s]: SUM([r])}", "MADEUP([r])", "SPLIT([s],[s2],1)",
])
def test_unknown_things_are_refused_not_guessed(text):
    with pytest.raises(Unsupported):
        dax(text, F.is_table_calc(F.parse(text)) if isinstance(F.parse(text), F.Call) else False)


@pytest.mark.parametrize("text", ["SUM([r]", "IF [b] THEN 1", "[r] + ", "CASE [s] END", "1 2"])
def test_broken_formulas_raise(text):
    with pytest.raises(F.FormulaError):
        F.parse(text)
