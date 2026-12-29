"""Read a .twb (XML) into the classes in model.py."""

from __future__ import annotations

import re
from dataclasses import replace
from pathlib import Path

from lxml import etree

from .model import (
    Column, Dashboard, DataSource, Filter, Instance, Issue, Parameter, Period, TextRun,
    Relation, Table, TableCalc, Workbook, Worksheet, Zone,
)
from .package import InputProblem

# Tableau counts the rows of a table through a hidden column with a two-part name.
ROWS_OF = "__tableau_internal_object_id__].["
FIELD = re.compile(r"\[((?:[^\]]|\]\])+)\]\.\[((?:__tableau_internal_object_id__\]\.\[)?(?:[^\]]|\]\])+)\]")
FLAG = re.compile(r"^_\.fcp\.\w+\.(true|false)\.\.\.(.+)$")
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


def drop_flags(xml) -> None:
    """Newer workbooks write some items twice, once for old Tableau versions.

    Keep the version for current Tableau, under its normal name.
    """
    for e in list(xml.iter(etree.Element)):
        m = FLAG.match(e.tag)
        if m and m.group(1) == "false":
            e.getparent().remove(e)
            continue
        if m:
            e.tag = m.group(2)
        for k in list(e.attrib):
            a = FLAG.match(k)
            if a:
                v = e.attrib.pop(k)
                if a.group(1) == "true":
                    e.set(a.group(2), v)


def read(twb: Path, root: Path, name: str) -> Workbook:
    parser = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=True)
    try:
        xml = etree.parse(str(twb), parser).getroot()
    except etree.XMLSyntaxError as e:
        raise InputProblem(f"{twb.name} is not valid XML: {e}") from e
    if xml.tag != "workbook":
        raise InputProblem(f"{twb.name} is not a Tableau workbook.")
    drop_flags(xml)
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
            if self.is_empty(w):
                self.issue("info", w.get("name"), "This sheet is empty in Tableau, so it is left out.")
            else:
                self.wb.worksheets.append(self.worksheet(w))
        for d in self.xml.findall("dashboards/dashboard"):
            self.wb.dashboards.append(self.dashboard(d))
        for s in self.xml.findall("stories/story"):
            self.issue("manual", s.get("name", "story"), "Stories are not converted yet.")
        self.actions()
        for r in self.xml.findall("datasource-relationships/datasource-relationship"):
            pairs = [(linked_field(m.get("key")), linked_field(m.get("value"))) for m in r.findall("column-mapping/map")]
            self.wb.blends.append((r.get("source"), r.get("target"), pairs))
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
            p.labels = {unquote(m.get("value")): m.get("alias") for m in c.findall("members/member") if m.get("alias")}
            if p.labels and not p.by_name:
                self.issue("check", p.caption, "Two values of this parameter have the same display name, so the converted list shows the stored values.")
            self.wb.parameters[p.name] = p

    def datasource(self, d) -> None:
        ds = DataSource(d.get("name"), (d.get("caption") or d.get("name")).strip())
        self.wb.datasources[ds.id] = ds
        starts = {o.get("fiscal-year-start") for o in d.iter("date-options", "column")} - {None, "", "0", "1", "january"}
        if starts:
            ds.problem = "its fiscal year does not start in January"
        weeks = {o.get("start-of-week") for o in d.iter("date-options", "column")} - {None, ""}
        ds.week_start = weeks.pop() if len(weeks) == 1 else "several days" if weeks else ""
        live = d.find("connection")
        named = d.find("connection/named-connections/named-connection/connection")
        ds.connection = (named if named is not None else live).get("class", "") if live is not None else ""
        extract = d.find("extract")
        records = d.findall("connection//metadata-record[@class='column']")
        for n in d.findall("connection/named-connections/named-connection"):
            c = n.find("connection")
            if c is not None:
                ds.files[n.get("name")] = dict(c.attrib)
        if live is not None:
            ds.files[""] = dict(live.attrib)
            ds.relation = live.find("relation")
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
                    remote=m.findtext("remote-name"), table=bare(m.findtext("object-id")),
                    parent=bare(m.findtext("parent-name")))
        self.related(ds, d)
        for c in d.findall("column"):
            self.column(ds, c)
        for s in d.iter("sort", "computed-sort", "manual-sort"):
            m = FIELD.search(s.get("column") or "")
            name = m.group(2) if m else bare(s.get("column"))
            name = re.sub(r"^[a-z]+:(.*):[a-z]+$", r"\1", name)
            if name in ds.columns:
                ds.columns[name].sorted = True
        ds.filters = [f for f in (self.filter(x, {}, ds.id) for x in d.findall("filter")) if f]

    def related(self, ds: DataSource, d) -> None:
        """Tables joined by relationships (Tableau 2020.2 and later)."""
        objects = d.findall("object-graph/objects/object")
        for o in objects:
            relation = o.find("properties[@context='']/relation")
            stored = o.find("properties[@context='extract']/relation")
            t = Table(o.get("id"), o.get("caption") or o.get("id"), relation,
                      stored.get("table") if stored is not None else None)
            name = ROWS_OF + t.id
            ds.columns[name] = Column(name, t.caption, "table", "measure", table=t.id if len(objects) > 1 else "")
            if len(objects) > 1:
                ds.related[t.id] = t
            elif relation is not None:
                ds.relation = relation
        if not ds.related:
            for c in ds.columns.values():
                c.table = ""
            return
        for c in ds.columns.values():  # records of an extract can leave out the table, but their parent is named after it
            if not c.table and c.parent in ds.related:
                c.table = c.parent
        for r in d.findall("object-graph/relationships/relationship"):
            a, b, e = r.find("first-end-point"), r.find("second-end-point"), r.find("expression")
            tests = [] if e is None else e.findall("expression") if e.get("op") == "AND" else [e]
            pairs = []
            for t in tests:
                sides = t.findall("expression")
                if t.get("op") != "=" or len(sides) != 2 or any(len(s) for s in sides):
                    pairs = []
                    break
                pairs.append((sides[0].get("op"), sides[1].get("op")))
            if not pairs:
                ds.problem = "two of its tables are related by something other than equal fields"
            ds.relations.append(Relation(
                a.get("object-id"), b.get("object-id"), pairs,
                a.get("guaranteed-value") == b.get("guaranteed-value") == "true",
                a.get("unique-key") == "true", b.get("unique-key") == "true"))
        if len(ds.relations) != len(ds.related) - 1:
            ds.problem = "its tables are not joined in one simple tree"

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
        role = re.match(r"\[(\w+)\](?:\.\[(\w+)\])?", c.get("semantic-role") or "")
        if role:  # [State].[Name], or [Geographical].[Latitude]
            col.geo = role.group(2) if role.group(1) == "Geographical" else role.group(1)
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
            m = FIELD.search(k.get("size-parameter") or "")
            if k.get("size-parameter"):
                col.bin_size, col.bin_param = None, m.group(2) if m else None

    # ---- sheets -------------------------------------------------------

    def instances(self, node) -> dict[tuple[str, str], Instance]:
        out = {}
        for dep in node.iter("datasource-dependencies"):
            for ci in dep.findall("column-instance"):
                out[(dep.get("datasource"), bare(ci.get("name")))] = Instance(
                    dep.get("datasource"), bare(ci.get("column")),
                    MONTH_YEAR.get(ci.get("derivation"), ci.get("derivation", "None")), ci.get("type", "nominal"),
                    ci.find("table-calc") is not None, table_calc(ci.findall("table-calc")))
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
        if "].[Action (" in ref or "].[Tooltip (" in ref:
            return self.action_filter(f, known, "tooltip" if "].[Tooltip (" in ref else "action")
        inst = self.field(ref, known) or (Instance(ds, bare(ref)) if ds and ref else None)
        if ds and inst and inst.column not in self.wb.datasources[ds].columns:
            column, how = linked_field(f"[{ds}].[{inst.column}]")  # a filter on the data source itself, such as [yr:Date:ok]
            if how == "?":
                return Filter(inst, "unsupported", detail="this kind of field")
            inst = Instance(ds, column, how)
        if inst is None:
            return Filter(Instance("", f.get("column") or ""), "unsupported", detail="unknown field")
        if f.get("class") == "quantitative":
            low, high = f.findtext("min"), f.findtext("max")
            if low is None and high is None:
                included = f.get("included-values", "")
                if included in ("non-null", "in-range"):  # the other choice is in-range-or-null
                    return Filter(inst, "notin", [None])
                return Filter(inst, "all") if included in ("all", "") else Filter(
                    inst, "unsupported", detail=f"included values: {included}")
            return Filter(inst, "range", low=low, high=high)
        if f.get("class") == "relative-date":
            p = period(f)
            if p is None or (ds and (p.anchor is None or p.last == 0)):  # the data itself cannot lose other rows each day
                return Filter(inst, "unsupported", detail="this form of a relative date filter")
            return Filter(inst, "relative", period=p)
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
                if kids[1].get("function") == "range":
                    return Filter(inst, "notrange", low=unquote(kids[1].get("from")), high=unquote(kids[1].get("to")))
        if fn == "filter" and g.get("expression") and [k.get("function") for k in g] == ["level-members"]:
            return Filter(inst, "test", test=g.get("expression"))
        if fn == "end" and top_filter(g):
            return Filter(inst, "top", top=top_filter(g))
        if fn == "end":
            return Filter(inst, "unsupported", detail="this form of a top or bottom filter")
        return Filter(inst, "unsupported", detail=f"filter type '{fn}'")

    def sheet_filter(self, x, known) -> Filter | None:
        f = self.filter(x, known)
        if f and re.search(r"\]\.\[my:", x.get("column") or "") and f.kind != "all":
            f = first_days(f)
        if f:
            f.context = x.get("context") == "true"
            f.hidden = x.get("kind") == "hide"
            if x.get("kind") not in (None, "hide"):
                return Filter(f.field, "unsupported", detail=f"a filter of the kind '{x.get('kind')}'")
        return f

    def action_filter(self, f, known, how: str) -> Filter:
        """What a dashboard action had selected when the workbook was saved."""
        m = FIELD.search(f.get("column"))
        ds, shown = m.group(1), Instance(m.group(1), m.group(2))
        nodes = list(f.iter("groupfilter"))
        if all(n.get("function") in ("level-members", "crossjoin") for n in nodes):
            return Filter(shown, "all", detail=how)
        levels = {bare(n.get("level")) for n in nodes if n.get("level")}
        values = members(nodes[0])
        if len(levels) == 1 and values is not None:
            level = levels.pop()
            inst = known.get((ds, level)) or Instance(ds, level)
            if inst.column in self.wb.datasources[ds].columns:
                return Filter(inst, "in", values, detail=how)
        return Filter(shown, "unsupported", detail="a dashboard action's saved selection")

    @staticmethod
    def is_empty(w) -> bool:
        """A sheet that nobody has put anything on, not even a title of its own."""
        t = w.find("table")
        used = [*t.findall("view/datasources/datasource"), *t.iterfind(".//encodings/*"), *t.iterfind(".//customized-label"), *w.iterfind("layout-options/title")]
        return not used and not (t.findtext("rows") or "").strip() and not (t.findtext("cols") or "").strip()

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
                line = {**r.attrib, "parts": str(len(r))} if len(r) else dict(r.attrib)  # parts: a band or a distribution
                if line not in refs:
                    refs.append(line)
        title = w.find("layout-options/title")
        sheet = Worksheet(
            name, sources, self.shelf(t.findtext("rows"), known), self.shelf(t.findtext("cols"), known),
            marks, encodings, [f for f in (self.sheet_filter(x, known) for x in t.findall("view/filter")) if f],
            self.runs(title, known) if title is not None else None, ref_lines=refs,
            folded=any(e.get("fold") == "true" for e in t.iter("encoding")))
        sheet.has_map = t.find("view/mapsources/mapsource") is not None
        sheet.names = {i: n for (_, n), i in known.items()}
        sheet.defined = {f"[{ds}].[{n}]": i for (ds, n), i in known.items()}
        sheet.same_scale = any(e.get("attr") == "space" and e.get("synchronized") == "true" for e in t.iter("encoding"))
        axes = [p for p in t.findall("panes/pane") if p.get("x-axis-name") or p.get("y-axis-name")]
        for p in axes:
            on_axis = self.field(p.get("x-axis-name") or p.get("y-axis-name"), known)
            if on_axis:
                sheet.axis_marks.append((on_axis, p.find("mark").get("class") if p.find("mark") is not None else "Automatic"))
        on = [{self.field(e.get("column"), known) for e in p.findall("encodings/*")} for p in axes]
        sheet.uneven = set().union(*on) - set.intersection(*on) - {None} if on else set()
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
            if "interpolated" in (e.get("type") or "") and e in t.iter("encoding") and (what := self.field(ref, known)):
                palette = e.find("color-palette")
                sheet.scales.append((what, {k: v for k, v in e.attrib.items() if k not in ("attr", "field")},
                                     palette.get("type") or "" if palette is not None else "", [c.text or "" for c in e.findall("color-palette/color")]))
        written = [p for p in axes or t.findall("panes/pane") if p.find("encodings/text") is not None]
        sheet.beside_text = {self.field(e.get("column"), known) for p in written for e in p.findall("encodings/*")} - {None}
        shown = [{f.get("attr"): f.get("value") for f in p.iterfind(".//style-rule[@element='mark']/format")} for p in axes or t.findall("panes/pane")[:1]]
        written = [x.get("mark-labels-show") == "true" and x.get("mark-labels-mode") != "highlight" for x in shown]  # highlight: only on a click
        sheet.labels = "" if not any(written) else "all" if all(written) and {x.get("mark-labels-mode", "all") for x in shown} == {"all"} else "some"
        sheet.own_colors = any(r.get("fontcolor") for r in t.iterfind(".//customized-label//run"))
        # Re-key palettes from instance name to column name.
        by_name = {n: i.column for (_, n), i in known.items()}
        sheet.colors = {
            by_name.get(k) or re.sub(r"^[a-z]+:(.*):[a-z]+$", r"\1", k): v
            for k, v in sheet.colors.items()}
        for e in t.find("view").iter():
            what = self.field(e.get("column") or e.get("dimension-to-sort") or "", known) if "sort" in str(e.tag) else None
            if what:
                sheet.sorts.append((what, e.tag, e.get("direction") or ""))
        if any("sort" in str(e.tag) and e.tag != "natural-sort" for e in t.find("view").iter()):
            sheet.sorted = True
            sorts = [e for e in t.find("view").iter() if "sort" in str(e.tag) and e.get("column")]
            totals = [(e.get("column") or e.get("dimension-to-sort"), e.get("direction"), e.get("using") or e.get("measure-to-sort-by"))
                      for e in t.find("view").iter("computed-sort", "shelf-sort-v2")]
            for column, direction, using in totals:
                what, by = self.field(column or "", known), self.field(using or "", known)
                others = [x for x in sorts if x.get("column") == column and x.tag != "computed-sort"]
                if what and by and direction in ("ASC", "DESC") and [x[0] for x in totals].count(column) == 1 and not others:
                    sheet.total_orders.append((what, direction, by))
            for e in sorts:
                values = [unquote(b.text) for b in e.findall("dictionary/bucket")]
                alone = [x.get("column") for x in sorts].count(e.get("column")) == 1
                if e.tag == "manual-sort" and alone and e.get("direction") == "ASC" and values and None not in values:
                    sheet.orders.append((self.field(e.get("column"), known), values))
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


SHORT = {"none": "None", "yr": "Year", "qr": "Quarter", "mn": "Month", "dy": "Day", "tyr": "Year-Trunc",
         "tqr": "Quarter-Trunc", "tmn": "Month-Trunc", "twk": "Week-Trunc", "tdy": "Day-Trunc"}


MONTH_YEAR = {"MY": "Month-Trunc"}  # month and year: the same months, stored in filters as 202307


def first_days(f: Filter) -> Filter:
    """A filter on months written as 202307, with the first day of each month instead."""
    values = [*f.values, f.low, f.high]
    if f.kind not in ("in", "notin", "range") or not all(v is None or re.fullmatch(r"\d{4}(0[1-9]|1[0-2])", v) for v in values):
        return Filter(f.field, "unsupported", detail="this kind of filter on a month and year")
    day = [v and f"#{v[:4]}-{v[4:]}-01#" for v in values]
    return Filter(f.field, f.kind, day[:-2], low=day[-2], high=day[-1])


RELATIVE = {"class", "column", "context", "filter-group", "first-period", "include-future", "include-null", "kind", "last-period",
            "period-anchor", "period-type", "period-type-v2"}


def period(f) -> Period | None:
    """The periods a relative date filter keeps. None for any form that is not known."""
    part = f.get("period-type-v2") or f.get("period-type")
    anchor = re.fullmatch(r"#(\d{4}-\d\d-\d\d)( 00:00:00)?#", f.get("period-anchor") or "")
    first, last = f.get("first-period") or "", f.get("last-period") or ""
    if (set(f.keys()) - RELATIVE or len(f) or part not in ("year", "quarter", "month", "week", "day") or (f.get("period-anchor") and not anchor)
            or not re.fullmatch(r"-?\d+", first) or not re.fullmatch(r"-?\d+", last) or int(first) > int(last)
            or f.get("include-future") not in ("true", "false") or f.get("include-null") not in ("true", "false")
            or (int(last) > 0 and f.get("include-future") == "false")):
        return None
    return Period(part, int(first), int(last), anchor and anchor.group(1), f.get("include-future") == "true", f.get("include-null") == "true")


def linked_field(ref: str | None) -> tuple[str, str]:
    """(column, derivation) of a field that links two data sources. Unknown derivations become '?'."""
    m = FIELD.search(ref or "")
    if not m:
        return "", "?"
    name = m.group(2).replace("]]", "]")
    k = re.match(r"^([a-z]+):(.*):[a-z]+$", name)
    return (k.group(2), SHORT.get(k.group(1), "?")) if k else (name, "None")


def table_calc(nodes) -> TableCalc | None:
    """Read a table calculation. None if any setting on it is unfamiliar."""
    if not nodes:
        return None
    if [x.get("type") for x in nodes] == ["CumTotal", "PctTotal"]:  # a running total, then its percent of the total: a Pareto line
        first, second = table_calc(nodes[:1]), table_calc(nodes[1:])
        same = first and second and (first.direction, first.along) == (second.direction, second.along)
        return replace(first, kind="CumPct") if same else None
    n = nodes[0]
    for x in nodes[1:]:  # settings of the table calculations inside a formula: known only if all are the same
        same = {k: v for k, v in x.attrib.items() if k != "field"} == n.attrib and "type" not in n.attrib
        if not same or "field" not in x.attrib or [c.attrib for c in x] != [c.attrib for c in n]:
            return None
    along = [n.get("ordering-field")] if n.get("ordering-field") else []
    along += [o.get("field") for o in n.findall("order")]
    names = [FIELD.search(a or "") for a in along]
    kind = n.get("type", "Typed")
    own = {"PctTotal": {"aggregation"}, "CumTotal": {"aggregation"}, "Typed": set(), "Rank": {"rank-options"},
           "WindowTotal": {"aggregation", "from", "to", "window-options"},
           "Difference": {"diff-options"}, "PctDiff": {"diff-options"}}.get(kind)
    if (own is None or set(n.attrib) - own - {"type", "ordering-type", "ordering-field"}
            or any(c.tag not in ("order", "address") for c in n) or None in names
            or (n.get("ordering-type") == "Field") != bool(names)):
        return None
    fn, window, whole = n.get("aggregation", "Sum"), (0, 0), False
    address = [v.text or "" for v in n.findall("address/value")]
    if kind in ("Difference", "PctDiff"):
        if n.get("diff-options") != "Relative" or len(address) != 1 or not re.fullmatch(r"-[1-9]\d*", address[0]):
            return None
        window = (int(address[0]), 0)
    elif address:
        return None
    if kind == "WindowTotal":
        options = n.get("window-options", "").split(",")
        a, b = n.get("from", ""), n.get("to", "")
        if "IncludeCurrent" not in options or not re.fullmatch(r"-\d+|0", a) or not re.fullmatch(r"\d+", b):
            return None
        window, whole = (int(a), int(b)), "NullIfIncomplete" in options
    if fn not in ("Sum", "Avg", "Min", "Max") or (fn != "Sum" and kind != "WindowTotal") or (kind == "Rank" and not n.get("rank-options")):
        return None
    return TableCalc(kind, n.get("ordering-type"), tuple(dict.fromkeys(m.group(2).replace("]]", "]") for m in names)),
                     fn, window, whole, n.get("rank-options", ""))


def top_filter(g) -> tuple[str, str, bool] | None:
    """(how many, formula, whether the smallest stay) of a filter that keeps one end of the values, largest first. None for any other form."""
    order = g.findall("groupfilter")
    if (g.get("end") not in ("top", "bottom") or g.get("units") != "records" or not g.get("count") or len(order) != 1
            or order[0].get("function") != "order" or order[0].get("direction") != "DESC" or not order[0].get("expression")):
        return None
    inner = order[0].findall("groupfilter")
    if len(inner) != 1 or inner[0].get("function") != "level-members":
        return None
    return g.get("count"), order[0].get("expression"), g.get("end") == "bottom"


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
