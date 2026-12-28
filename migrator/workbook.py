"""Read a .twb (XML) into the classes in model.py."""

from __future__ import annotations

import re
from pathlib import Path

from lxml import etree

from .model import (
    Column, Dashboard, DataSource, Filter, Instance, Issue, Parameter, TextRun,
    Workbook, Worksheet, Zone,
)
from .package import InputProblem

FIELD = re.compile(r"\[((?:[^\]]|\]\])+)\]\.\[((?:[^\]]|\]\])+)\]")
GENERATED = {"Latitude (generated)", "Longitude (generated)", "Geometry (generated)"}
HARMLESS_ZONES = {"layout-basic", "layout-flow", "empty", "dashboard-object"}


def bare(name: str | None) -> str:
    name = name or ""
    if name.startswith("[") and name.endswith("]"):
        name = name[1:-1]
    return name.replace("]]", "]")


def unquote(value: str | None) -> str | None:
    if value is None or value == "%null%":
        return None
    if len(value) >= 2 and value[0] == value[-1] == '"':
        return value[1:-1].replace('\\"', '"')
    return value


def read(twb: Path, root: Path, name: str) -> Workbook:
    parser = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=True)
    try:
        xml = etree.parse(str(twb), parser).getroot()
    except etree.XMLSyntaxError as e:
        raise InputProblem(f"{twb.name} is not valid XML: {e}") from e
    if xml.tag != "workbook":
        raise InputProblem(f"{twb.name} is not a Tableau workbook.")
    return _Reader(xml, root, name).run()


class _Reader:
    def __init__(self, xml, root: Path, name: str):
        self.xml = xml
        self.wb = Workbook(name, xml.get("version", ""), root, {}, {}, [], [], [])

    def issue(self, level: str, where: str, message: str) -> None:
        self.wb.issues.append(Issue(level, where, message))

    def run(self) -> Workbook:
        for d in self.xml.findall("datasources/datasource"):
            if d.get("name") == "Parameters":
                self.parameters(d)
            else:
                self.datasource(d)
        # Sheets carry their own copies of fields. Use them to fill gaps.
        for dep in self.xml.iter("datasource-dependencies"):
            ds = self.wb.datasources.get(dep.get("datasource"))
            if ds:
                for c in dep.findall("column"):
                    if bare(c.get("name")) not in ds.columns:
                        self.column(ds, c)
        for w in self.xml.findall("worksheets/worksheet"):
            self.wb.worksheets.append(self.worksheet(w))
        for d in self.xml.findall("dashboards/dashboard"):
            self.wb.dashboards.append(self.dashboard(d))
        for s in self.xml.findall("stories/story"):
            self.issue("manual", s.get("name", "story"), "Stories are not converted yet.")
        self.actions()
        if self.xml.find("datasource-relationships") is not None:
            blended = [w.name for w in self.wb.worksheets if len(w.datasources) > 1]
            if blended:
                self.issue("manual", ", ".join(blended),
                           "These sheets blend several data sources. Blends are not converted yet.")
        return self.wb

    # ---- data sources -------------------------------------------------

    def parameters(self, d) -> None:
        for c in d.findall("column"):
            r = c.find("range")
            p = Parameter(
                name=bare(c.get("name")),
                caption=(c.get("caption") or bare(c.get("name"))).strip(),
                datatype=c.get("datatype", "string"),
                value=unquote(c.get("value")) or "",
                domain=c.get("param-domain-type", "any"),
                members=[unquote(m.get("value")) or "" for m in c.findall("members/member")],
            )
            if r is not None:
                p.range_min, p.range_max, p.range_step = r.get("min"), r.get("max"), r.get("granularity")
            if any(m.get("alias") for m in c.findall("members/member")):
                self.issue("check", p.caption, "This parameter shows display names. The converted list shows the stored values.")
            self.wb.parameters[p.name] = p

    def datasource(self, d) -> None:
        ds = DataSource(d.get("name"), (d.get("caption") or d.get("name")).strip())
        self.wb.datasources[ds.id] = ds
        live = d.find("connection")
        named = d.find("connection/named-connections/named-connection/connection")
        ds.connection = (named if named is not None else live).get("class", "") if live is not None else ""
        extract = d.find("extract")
        records = d.findall("connection//metadata-record[@class='column']")
        if extract is not None and extract.get("enabled", "true") == "true":
            conn = extract.find("connection")
            if conn is not None:
                ds.extract_file = conn.get("dbname")
                records = conn.findall(".//metadata-record[@class='column']") or records
        ds.tables = sorted({bare(m.findtext("parent-name")) for m in records})
        for m in records:
            local = bare(m.findtext("local-name"))
            if local and local not in ds.columns:
                kind = m.findtext("local-type") or "string"
                numeric = kind in ("integer", "real")
                ds.columns[local] = Column(
                    local, local, kind, "measure" if numeric else "dimension",
                    remote=m.findtext("remote-name"))
        for c in d.findall("column"):
            self.column(ds, c)
        ds.filters = [f for f in (self.filter(x, {}, ds.id) for x in d.findall("filter")) if f]
        if len(ds.tables) > 1 and ds.extract_file:
            self.issue("manual", ds.caption, "This extract holds several related tables. Only single-table extracts are converted so far.")

    def column(self, ds: DataSource, c) -> None:
        name = bare(c.get("name"))
        if name.startswith(":"):
            return
        col = ds.columns.get(name) or Column(name, name)
        ds.columns[name] = col
        col.caption = (c.get("caption") or name).strip()
        col.datatype = c.get("datatype", col.datatype)
        col.role = c.get("role", col.role)
        col.fmt = c.get("default-format")
        for a in c.findall("aliases/alias"):
            key = unquote(a.get("key"))
            if key is not None:
                col.aliases[key] = a.get("value", "")
        k = c.find("calculation")
        if k is None:
            return
        col.calc_class = k.get("class")
        if col.calc_class == "tableau":
            col.formula = k.get("formula") or ""
        elif col.calc_class == "categorical-bin":
            col.group_source = bare(k.get("column"))
            col.groups = [
                (unquote(b.get("value")) or "", [unquote(v.text) or "" for v in b.findall("value")])
                for b in k.findall("bin")
            ]
        elif col.calc_class == "bin":
            col.formula = k.get("formula")
            col.bin_size, col.bin_peg = k.get("size"), k.get("peg", "0")
            if k.get("size-parameter"):
                col.bin_size = None

    # ---- sheets -------------------------------------------------------

    def instances(self, node) -> dict[tuple[str, str], Instance]:
        out = {}
        for dep in node.iter("datasource-dependencies"):
            for ci in dep.findall("column-instance"):
                out[(dep.get("datasource"), bare(ci.get("name")))] = Instance(
                    dep.get("datasource"), bare(ci.get("column")),
                    ci.get("derivation", "None"), ci.get("type", "nominal"),
                    ci.find("table-calc") is not None)
        return out

    def field(self, ref: str, known) -> Instance | None:
        m = FIELD.search(ref or "")
        if not m:
            return None
        ds, name = m.group(1), m.group(2).replace("]]", "]")
        if name == ":Measure Names":
            return Instance(ds, name, special="measure_names")
        if name == "Multiple Values":
            return Instance(ds, name, special="measure_values")
        if name in GENERATED:
            return Instance(ds, name, special="generated")
        return known.get((ds, name)) or Instance(ds, name)

    def shelf(self, text: str | None, known) -> list[Instance]:
        return [self.field(m.group(0), known) for m in FIELD.finditer(text or "")]

    def runs(self, node, known) -> list[TextRun]:
        out: list[TextRun] = []
        for r in node.iter("run"):
            style = dict(bold=r.get("bold") == "true", color=r.get("fontcolor"),
                         font=r.get("fontname"),
                         size=float(r.get("fontsize")) if r.get("fontsize") else None)
            text = (r.text or "").replace("Æ\n", "\n").replace("Æ", "")
            pos = 0
            for m in FIELD.finditer(text):
                before = text[pos:m.start()]
                out.append(TextRun(before, **style))
                out.append(TextRun(field=self.field(m.group(0), known), **style))
                pos = m.end()
            out.append(TextRun(text[pos:], **style))
        # Tableau wraps field references in < >, sometimes across runs.
        for i, r in enumerate(out):
            if r.field:
                if i and out[i - 1].text.endswith("<"):
                    out[i - 1].text = out[i - 1].text[:-1]
                if i + 1 < len(out) and out[i + 1].text.startswith(">"):
                    out[i + 1].text = out[i + 1].text[1:]
        return [r for r in out if r.field or r.text]

    def filter(self, f, known, ds: str | None = None) -> Filter | None:
        ref = f.get("column") or ""
        inst = self.field(ref, known) or (Instance(ds, bare(ref)) if ds and ref else None)
        if inst is None:
            return Filter(Instance("", f.get("column") or ""), "unsupported", detail="unknown field")
        if f.get("class") == "quantitative":
            low, high = f.findtext("min"), f.findtext("max")
            if low is None and high is None:
                included = f.get("included-values", "")
                return Filter(inst, "all") if included in ("all", "") else Filter(
                    inst, "unsupported", detail=f"included values: {included}")
            return Filter(inst, "range", low=low, high=high)
        if f.get("class") != "categorical":
            return Filter(inst, "unsupported", detail=f"{f.get('class')} filter")
        g = f.find("groupfilter")
        if g is None:
            return Filter(inst, "all")
        fn = g.get("function")
        if fn == "level-members":
            return Filter(inst, "all")
        if fn == "range":
            return Filter(inst, "range", low=unquote(g.get("from")), high=unquote(g.get("to")))
        if fn in ("member", "union"):
            values = members(g)
            if values is not None:
                return Filter(inst, "in", values)
        if fn == "except":
            kids = g.findall("groupfilter")
            if len(kids) == 2 and kids[0].get("function") == "level-members":
                values = members(kids[1])
                if values is not None:
                    return Filter(inst, "notin", values)
        return Filter(inst, "unsupported", detail=f"filter type '{fn}'")

    def worksheet(self, w) -> Worksheet:
        t = w.find("table")
        name = w.get("name")
        known = self.instances(t)
        sources = [d.get("name") for d in t.findall("view/datasources/datasource") if d.get("name") != "Parameters"]
        encodings, marks, refs = [], [], []
        for p in t.findall("panes/pane"):
            m = p.find("mark")
            cls = m.get("class") if m is not None else "Automatic"
            if cls not in marks:
                marks.append(cls)
            for e in p.findall("encodings/*"):
                inst = self.field(e.get("column"), known)
                if inst and (e.tag, inst) not in encodings:
                    encodings.append((e.tag, inst))
            for r in p.findall("reference-line"):
                if dict(r.attrib) not in refs:
                    refs.append(dict(r.attrib))
        title = w.find("layout-options/title")
        sheet = Worksheet(
            name, sources, self.shelf(t.findtext("rows"), known), self.shelf(t.findtext("cols"), known),
            marks, encodings, [f for f in (self.filter(x, known) for x in t.findall("view/filter")) if f],
            self.runs(title, known) if title is not None else None, ref_lines=refs,
            folded=any(e.get("fold") == "true" for e in t.iter("encoding")))
        for e in list(t.iter("encoding")) + list(self.xml.findall("datasources/datasource//style-rule[@element='mark']/encoding")):
            if e.get("attr") != "color":
                continue
            ref = e.get("field") or ""
            if e.get("type") == "palette":
                key = bare(FIELD.search(ref).group(0).split("].", 1)[1]) if FIELD.search(ref) else bare(ref)
                sheet.colors.setdefault(key, {
                    unquote(b.text) or "": m.get("to") for m in e.findall("map") for b in m.findall("bucket")})
            elif e.get("type") == "interpolated" and e in t.iter("encoding"):
                sheet.gradient = dict(e.attrib)
        # Re-key palettes from instance name to column name.
        by_name = {n: i.column for (_, n), i in known.items()}
        sheet.colors = {
            by_name.get(k) or re.sub(r"^[a-z]+:(.*):[a-z]+$", r"\1", k): v
            for k, v in sheet.colors.items()}
        if t.find("view/computed-sort") is not None or t.find("view/sort") is not None:
            self.issue("check", name, "This sheet has a custom sort order. Check the order in Power BI.")
        return sheet

    # ---- dashboards ---------------------------------------------------

    def dashboard(self, d) -> Dashboard:
        size = d.find("size")
        w = int(float((size.get("maxwidth") or size.get("minwidth") or 1280) if size is not None else 1280))
        h = int(float((size.get("maxheight") or size.get("minheight") or 720) if size is not None else 720))
        board = Dashboard(d.get("name"), w, h, [])
        zones = d.find("zones")
        known = self.instances(d)
        for z in zones.iter("zone") if zones is not None else []:
            kind = z.get("type-v2") or z.get("type")
            box = [float(z.get(k) or 0) / 100000 for k in ("x", "y", "w", "h")]
            box = [box[0] * w, box[1] * h, box[2] * w, box[3] * h]
            if kind in HARMLESS_ZONES:
                continue
            if kind is None and z.get("name"):
                board.zones.append(Zone("sheet", *box, name=z.get("name"),
                                        show_title=z.get("show-title") != "false"))
            elif kind == "text":
                node = z.find("formatted-text")
                board.zones.append(Zone("text", *box, runs=self.runs(node, known) if node is not None else []))
            elif kind == "bitmap":
                board.zones.append(Zone("image", *box, name=z.get("param") or ""))
            elif kind == "paramctrl":
                board.zones.append(Zone("parameter", *box, name=bare((z.get("param") or "").split("].", 1)[-1])))
            elif kind == "filter":
                board.zones.append(Zone("filter", *box, name=z.get("param") or ""))
                inst = self.field(z.get("param"), known)
                board.zones[-1].runs = [TextRun(field=inst)] if inst else []
            elif kind in ("color", "size", "shape", "map"):
                board.zones.append(Zone("legend", *box, name=z.get("name") or ""))
            elif kind == "title":
                board.zones.append(Zone("text", *box, runs=[TextRun(board.name, bold=True, size=18)]))
            elif kind is not None:
                self.issue("manual", board.name, f"A dashboard item of type '{kind}' is not converted yet.")
        return board

    def actions(self) -> None:
        for a in self.xml.findall("actions/*"):
            if a.tag not in ("action", "nav-action", "edit-parameter-action", "edit-group-action"):
                continue
            link = a.find("link")
            src = a.find("source")
            m = re.fullmatch(r"<\[([^\]]+)\]>", (link.get("expression") or "") if link is not None else "")
            if m and src is not None and src.get("datasource"):
                self.wb.url_columns.append((src.get("datasource"), m.group(1)))
            else:
                self.issue("manual", a.get("caption") or a.get("name") or "action",
                           "This dashboard action is not converted yet. Power BI cross-filters visuals by default.")


def members(g) -> list[str | None] | None:
    """Collect the values of a member filter, or None if it is anything else."""
    if g.get("function") == "member":
        return [unquote(g.get("member"))]
    if g.get("function") == "union":
        out: list[str | None] = []
        for k in g.findall("groupfilter"):
            sub = members(k)
            if sub is None:
                return None
            out += sub
        return out
    return None
