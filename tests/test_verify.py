"""The comparison itself must notice wrong numbers, missing rows and failed queries."""

import pytest

from migrator import verify

XML = """<return xmlns="urn:schemas-microsoft-com:xml-analysis"><root xmlns="urn:schemas-microsoft-com:xml-analysis:rowset"
 xmlns:xsd="http://www.w3.org/2001/XMLSchema" xmlns:sql="urn:schemas-microsoft-com:xml-sql">
<xsd:schema><xsd:complexType name="row"><xsd:sequence><xsd:element name="C0" sql:field="'T'[a]"/><xsd:element name="C1" sql:field="[n]"/>
</xsd:sequence></xsd:complexType></xsd:schema>{}</root></return>"""
SHEET = {"sheet": "s", "row_shown": False, "columns": [{"label": "n", "measure": True}, {"label": "a", "measure": False}]}
WANT = [["1.5", "x"], ["2", None]]  # in the sheet's own column order


def answer(tmp_path, rows):
    f = tmp_path / "a.xml"
    f.write_text(XML.format("".join(f"<row>{r}</row>" for r in rows)))
    return verify.read_answer(f)


def test_equal_numbers_match_in_any_order_and_form(tmp_path):
    got = answer(tmp_path, ["<C1>2.0</C1>", "<C0>x</C0><C1>1.5000000000000002</C1>"])
    assert got == [[None, "2.0"], ["x", "1.5000000000000002"]]
    assert verify.compare_sheet(SHEET, WANT, got)["matches"]


@pytest.mark.parametrize("rows", [
    ["<C1>2</C1>"], ["<C1>2</C1>", "<C0>x</C0><C1>1.6</C1>"], ["<C1>2</C1>", "<C0>X</C0><C1>1.5</C1>"],
    ["<C0></C0><C1>2</C1>", "<C0>x</C0><C1>1.5</C1>"]])
def test_differences_are_found(tmp_path, rows):
    assert not verify.compare_sheet(SHEET, WANT, answer(tmp_path, rows))["matches"]


def test_failed_query_is_an_error(tmp_path):
    f = tmp_path / "a.xml"
    f.write_text('<root xmlns="urn:x"><Messages><Error Description="no such column"/></Messages></root>')
    with pytest.raises(ValueError, match="no such column"):
        verify.read_answer(f)


def test_dates_and_truth_values():
    assert verify.same("2020-01-02", "2020-01-02T00:00:00") and not verify.same("2020-01-02", "2020-01-03T00:00:00")
    assert verify.same("True", "true") and not verify.same(None, "0")


def test_rows_power_bi_leaves_out_are_counted_and_joined_text_may_be_empty(tmp_path):
    r = verify.compare_sheet(SHEET, WANT + [[None, "z"]], answer(tmp_path, ["<C1>2</C1>", "<C0>x</C0><C1>1.5</C1>"]))
    assert r["matches"] and r["empty_rows"] == 1
    joined = {**SHEET, "columns": [{"label": "n", "measure": True, "text_list": True}, SHEET["columns"][1]]}
    assert verify.compare_sheet(joined, [[None, "x"]], answer(tmp_path, ["<C0>x</C0><C1></C1>"]))["matches"]
    assert not verify.compare_sheet(SHEET, [[None, "x"]], answer(tmp_path, ["<C0>x</C0><C1>0</C1>"]))["matches"]
