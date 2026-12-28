"""Whole runs on the sample workbook and on broken input."""

import csv
import json
import shutil
import stat
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

import pytest

from migrator import check, package
from migrator.package import InputProblem
from migrator.pipeline import run



def sample() -> Path | None:
    """The Urban Audit sample. Zipped again if the folder holds it unpacked."""
    folder = Path(__file__).parent.parent / "sample_dashboards"
    packed = next(folder.rglob("Urban Audit*.twbx"), None)
    loose = next(folder.rglob("Urban Audit*.twb"), None)
    if packed or not loose:
        return packed
    made = Path(tempfile.mkdtemp()) / f"{loose.stem}.twbx"
    with zipfile.ZipFile(made, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(loose.parent.rglob("*")):
            z.write(f, f.relative_to(loose.parent))
    return made


SAMPLE = sample()
needs_sample = pytest.mark.skipif(SAMPLE is None, reason="the sample workbook is not here")


def quiet(**_):
    pass


@pytest.fixture(scope="module")
def done(tmp_path_factory):
    out = tmp_path_factory.mktemp("out")
    return run(str(SAMPLE), str(out), quiet, use_claude=False)[0]


@needs_sample
def test_sample_converts_with_valid_files(done):
    assert (done["sheets"], done["sheets_manual"], done["file_problems"], done["expected"]) == (16, 0, 0, 16)
    assert done["formulas_manual"] == 0 and done["numbers_verified"] is False


@needs_sample
def test_expected_numbers_match_tableaus_own_saved_results(done):
    """The sample carries Tableau's cached answer for one sheet. Ours must agree."""
    folder = Path(done["folder"])
    rows = list(csv.reader(open(folder / "checks" / "WebReferences.expected.csv", encoding="utf-8")))[1:]
    caches = [f.read_bytes().decode("utf-16le", "ignore") for f in folder.rglob("TwbxResultsCacheV3/*/.bin")]
    full = [c for c in caches if all(label in c and url in c for _, label, url in rows)]
    assert len(rows) == 19 and full


@needs_sample
def test_same_input_gives_same_project(done, tmp_path):
    again = run(str(SAMPLE), str(tmp_path), quiet, use_claude=False)[0]
    for part in ("*.Report/definition/**/*.json", "*.SemanticModel/model.bim"):
        a = {p.name + p.parent.name: p.read_text() for p in Path(done["folder"]).glob(part)}
        b = {p.name + p.parent.name: p.read_text() for p in Path(again["folder"]).glob(part)}
        assert a and a == b


@needs_sample
def test_earlier_results_are_never_overwritten(tmp_path):
    a = run(str(SAMPLE), str(tmp_path), quiet, False)[0]["folder"]
    b = run(str(SAMPLE), str(tmp_path), quiet, False)[0]["folder"]
    assert a != b and Path(a).exists()


@needs_sample
@pytest.mark.parametrize("damage", ["missing", "corrupt"])
def test_bad_data_file_is_reported_and_its_sheets_marked(tmp_path, damage):
    broken = tmp_path / "broken.twbx"
    with zipfile.ZipFile(SAMPLE) as src, zipfile.ZipFile(broken, "w") as dst:
        for i in src.infolist():
            if i.filename.endswith("federated 5.hyper"):
                if damage == "corrupt":
                    dst.writestr(i.filename, b"not a hyper file")
                continue
            dst.writestr(i, src.read(i))
    r = run(str(broken), str(tmp_path / "out"), quiet, False)[0]
    assert r["file_problems"] == 0 and r["sheets_manual"] == 11
    assert "federated 5.hyper" in (Path(r["folder"]) / "MIGRATION_REPORT.md").read_text()


def test_bad_inputs_give_clear_messages(tmp_path):
    fake = tmp_path / "x.twbx"
    fake.write_bytes(b"PK\x03\x04 broken")
    for source in ("", str(tmp_path / "nope.twbx"), str(fake), "https://tableau.example.com/views/a/b"):
        with pytest.raises(InputProblem):
            run(source, str(tmp_path / "out"), quiet, False)


def test_public_link_becomes_a_download_address():
    assert package.download_url("https://public.tableau.com/app/profile/x/viz/My_Book/Sheet1") == \
        "https://public.tableau.com/workbooks/My_Book.twb"


def test_unsafe_package_paths_are_refused(tmp_path):
    z = tmp_path / "evil.twbx"
    with zipfile.ZipFile(z, "w") as f:
        f.writestr("../../evil.txt", "x")
    with pytest.raises(InputProblem):
        package.unpack(z, tmp_path / "w")
    assert not (tmp_path.parent / "evil.txt").exists()


def test_dax_check_catches_invented_names():
    ok = ({"'t'[a]"}, {"[m]"}, {"'t'"})
    assert check.check_dax("SUM('T'[a]) + [m]", *ok) == []
    for bad in ("SUM('T'[b])", "[nope]", "MAGIC('T'[a])", "SUM('T'[a]", "SUM('T'[a]) + x"):
        assert check.check_dax(bad, *ok)


WORKBOOK = """<workbook version="18.1"><datasources><datasource name="d" caption="D">
<connection class="federated"/>
<column name="[r]" datatype="real" role="measure"/>
<column name="[c]" caption="Running" datatype="real" role="measure"><calculation class="tableau" formula="WINDOW_STDEV(SUM([r]))"/></column>
</datasource></datasources><worksheets/></workbook>"""


def fake_claude(folder: Path, dax: str) -> None:
    exe = folder / "claude"
    answer = json.dumps({"structured_output": {"possible": True, "kind": "measure", "dax": dax, "why": "test"}})
    exe.write_text(f"#!/bin/sh\nif [ \"$1\" = auth ]; then echo '{{\"loggedIn\": true}}'; exit; fi\ncat > /dev/null\ncat <<'EOF'\n{answer}\nEOF\n")
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)


@pytest.mark.skipif(not shutil.which("sh"), reason="needs a shell")
@pytest.mark.parametrize("dax,accepted", [("SUM('D'[r])", 1), ("SUM('D'[invented])", 0)])
def test_claude_answers_are_checked_and_labelled(tmp_path, monkeypatch, dax, accepted):
    fake_claude(tmp_path, dax)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    book = tmp_path / "w.twb"
    book.write_text(WORKBOOK)
    r = run(str(book), str(tmp_path / "out"), quiet, True)[0]
    assert (r["formulas_claude"], r["formulas_manual"]) == (accepted, 1 - accepted)


def test_window_needs_its_key():
    import threading
    from migrator.window.server import make_server
    server, url, _ = make_server()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base, key = url.split("/?key=")

    def post(k, host=None):
        q = urllib.request.Request(base + "/events", b"{}", {"X-Key": k, **({"Host": host} if host else {})})
        try:
            return urllib.request.urlopen(q).status
        except urllib.error.HTTPError as e:
            return e.code
    assert (post(key), post("wrong"), post(key, "evil.example")) == (200, 403, 403)
    server.shutdown()


@needs_sample
def test_microsofts_validator_finds_no_errors(done):
    """Runs only where Microsoft's preview tool is installed:
    npm install -g @microsoft/powerbi-report-authoring-cli"""
    import subprocess
    exe = shutil.which("powerbi-report-author")
    if not exe:
        pytest.skip("powerbi-report-author is not installed")
    report = next(Path(done["folder"]).glob("*.Report"))
    r = subprocess.run([exe, "validate", str(report)], capture_output=True, text=True)
    assert json.loads(r.stdout)["data"]["errorCount"] == 0
