"""Numbers written on the marks of a chart."""

import json
from pathlib import Path

import pytest

import test_top_moving as base
from migrator.pipeline import run
from test_lines import chart
from test_top_moving import ITEM, SUM, YEAR


def labelled(xml, text="", **settings):
    """settings: the label settings of the marks, such as show='true'."""
    rules = "".join(f"<format attr='mark-labels-{k}' value='{v}'/>" for k, v in settings.items())
    xml = xml.replace("</pane>", f"<style><style-rule element='mark'>{rules}</style-rule></style></pane>")
    return xml.replace("<encodings>", f"<encodings><text column='[d].[{text}]'/>") if text else xml


SHEETS = {
    "written": labelled(chart("written"), show="true"), "same number": labelled(chart("same number"), SUM, show="true", cull="true"),
    "on a line": labelled(chart("on a line", across=(YEAR,), mark="Line"), show="true", mode="all"),
    "none": chart("none"), "off": labelled(chart("off"), show="false"), "on a click": labelled(chart("on a click"), show="true", mode="highlight"),
    "largest": labelled(chart("largest"), show="true", mode="range"), "ends": labelled(chart("ends", across=(YEAR,), mark="Line"), show="true", mode="line-ends"),
    "names": labelled(chart("names"), ITEM, show="true"),
}


def book(folder: Path) -> Path:
    return base.book(folder, sheets=SHEETS)


@pytest.fixture(scope="module")
def done(tmp_path_factory):
    folder = tmp_path_factory.mktemp("labels")
    r = run(str(book(folder)), str(folder / "out"), lambda **_: None, use_claude=False)[0]
    out = Path(r["folder"])
    assert r["file_problems"] == 0, (out / "MIGRATION_REPORT.md").read_text()
    looks = {s["sheet"]: s["looks"] for s in json.loads((out / "migration_report.json").read_text())["sheet_details"]}
    visuals = {}
    for p in out.rglob("visual.json"):
        v = json.loads(p.read_text())["visual"]
        for name in SHEETS:
            if f"\"'{name}'\"" in json.dumps(v):
                visuals[name] = v
    return looks, visuals


@pytest.mark.parametrize("name, shown", [("written", True), ("same number", True), ("on a line", True), ("none", False), ("off", False),
                                         ("on a click", False), ("largest", False), ("ends", False), ("names", False)])
def test_numbers_on_the_marks(done, name, shown):
    assert ("labels" in done[1][name].get("objects", {})) == shown


def test_what_is_not_written_is_named(done):
    assert all(any("some marks" in x for x in done[0][n]) for n in ("largest", "ends"))
    assert any("text written" in x for x in done[0]["names"])
    assert not any("written" in x for n in ("written", "same number", "on a line", "none", "off", "on a click") for x in done[0][n])
