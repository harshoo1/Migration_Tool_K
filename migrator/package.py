"""Find, identify and unpack Tableau files.

Files are identified by their first bytes, never by extension alone, because
renamed and half-downloaded files are common in real projects.
"""

from __future__ import annotations

import re
import shutil
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

WORKBOOKS = {".twb", ".twbx"}
MAX_UNPACKED = 20 * 1024**3
MAX_DOWNLOAD = 2 * 1024**3


class InputProblem(Exception):
    """The input cannot be used. The message is shown to the person as is."""


def identify(path: Path) -> str:
    """Return zip, xml, hyper, tde, xls or unknown."""
    with open(path, "rb") as f:
        head = f.read(64)
    if head.startswith(b"PK\x03\x04"):
        return "zip"
    if head.startswith(b"Hyper"):
        return "hyper"
    if head.startswith(b"\xd0\xcf\x11\xe0"):
        return "xls"
    if head.lstrip(b"\xef\xbb\xbf \r\n\t").startswith(b"<"):
        return "xml"
    if path.suffix.lower() == ".tde":
        return "tde"
    return "unknown"


def find_workbooks(source: str, work: Path) -> list[Path]:
    """Turn what the person typed (file, folder or link) into workbook files."""
    source = source.strip().strip('"').strip("'")
    if not source:
        raise InputProblem("Choose a Tableau file, a folder, or paste a link.")
    if re.match(r"https?://", source, re.I):
        return [download(source, work)]
    path = Path(source).expanduser()
    if not path.exists():
        raise InputProblem(f"Nothing was found at {path}.")
    if path.is_file():
        if path.suffix.lower() not in WORKBOOKS:
            raise InputProblem(f"{path.name} is not a Tableau workbook (.twb or .twbx).")
        return [path]
    found = sorted(
        p for p in path.rglob("*") if p.is_file() and p.suffix.lower() in WORKBOOKS
    )
    if not found:
        raise InputProblem(f"No .twb or .twbx file is inside {path}.")
    return found


def download_url(url: str) -> str:
    """Map a Tableau Public dashboard page to its workbook download address."""
    parts = urllib.parse.urlsplit(url)
    if parts.path.lower().endswith((".twb", ".twbx")):
        return url
    if (parts.hostname or "").lower() == "public.tableau.com":
        m = re.search(r"/viz/([^/]+)/", parts.path + "/") or re.search(
            r"/views/([^/]+)/", parts.path + "/"
        )
        if m:
            return f"https://public.tableau.com/workbooks/{m.group(1)}.twb"
    raise InputProblem(
        "This link needs a Tableau sign-in, which is not supported yet. In Tableau, "
        "choose Download > Tableau Workbook, then pick the downloaded file here."
    )


def download(url: str, work: Path) -> Path:
    target_url = download_url(url)
    folder = work / "download"
    folder.mkdir(parents=True, exist_ok=True)
    name = Path(urllib.parse.unquote(urllib.parse.urlsplit(target_url).path)).name
    target = folder / re.sub(r"[^\w .()-]", "_", name)
    request = urllib.request.Request(target_url, headers={"User-Agent": "migration-tool"})
    try:
        with urllib.request.urlopen(request, timeout=60) as r, open(target, "wb") as f:
            size = 0
            while block := r.read(1 << 20):
                size += len(block)
                if size > MAX_DOWNLOAD:
                    raise InputProblem("The file behind this link is over 2 GB.")
                f.write(block)
    except OSError as e:
        raise InputProblem(
            f"The workbook could not be downloaded ({e}). Its owner may have turned "
            "downloads off. Download it in Tableau and pick the file here."
        ) from e
    kind = identify(target)
    if kind not in ("zip", "xml"):
        raise InputProblem("The link did not return a Tableau workbook.")
    if kind == "xml" and b"<workbook" not in target.read_bytes()[:20000]:
        raise InputProblem("The link returned a web page, not a Tableau workbook.")
    # Tableau Public serves packaged workbooks under a .twb address.
    fixed = target.with_suffix(".twbx" if kind == "zip" else ".twb")
    if fixed != target:
        target.replace(fixed)
    return fixed


def unpack(workbook: Path, work: Path) -> tuple[Path, Path]:
    """Return (twb file, folder that data paths are relative to)."""
    kind = identify(workbook)
    if kind == "xml":
        return workbook, workbook.parent
    if kind != "zip":
        raise InputProblem(f"{workbook.name} is damaged or is not a Tableau workbook.")
    target = work / "unpacked"
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)
    try:
        with zipfile.ZipFile(workbook) as z:
            if sum(i.file_size for i in z.infolist()) > MAX_UNPACKED:
                raise InputProblem("The packaged workbook unpacks to more than 20 GB.")
            for info in z.infolist():
                out = (target / info.filename).resolve()
                if not out.is_relative_to(target.resolve()):
                    raise InputProblem("The package contains an unsafe file path.")
            z.extractall(target)
    except zipfile.BadZipFile as e:
        raise InputProblem(f"{workbook.name} is damaged: {e}.") from e
    twbs = sorted(target.rglob("*.twb"), key=lambda p: len(p.parts))
    if not twbs:
        raise InputProblem(f"{workbook.name} has no workbook inside it.")
    return twbs[0], target


def locate(root: Path, name: str) -> Path | None:
    """Find a data file by its recorded path, then by file name alone."""
    clean = name.replace("\\", "/")
    direct = root / clean
    try:
        if direct.is_file() and direct.resolve().is_relative_to(root.resolve()):
            return direct
    except OSError:
        return None
    base = Path(clean).name.lower()
    hits = [p for p in root.rglob("*") if p.is_file() and p.name.lower() == base]
    return hits[0] if len(hits) == 1 else None
