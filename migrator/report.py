"""Write the Power BI report (PBIR format): pages, visuals, filters, titles."""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

from .model import TextRun, Workbook, Zone
from .package import locate
from .semantic import Model
from .sheets import Field, Visual, VisualFilter

BASE = "https://developer.microsoft.com/json-schemas/fabric/item/report/definition/"
SCHEMAS = {k: f"{BASE}{k}/{v}/schema.json" for k, v in
           dict(visualContainer="2.4.0", page="2.0.0", report="3.0.0", versionMetadata="1.0.0", pagesMetadata="1.0.0").items()}
EQ, GT, GE, LT, LE = range(5)
SLICER_HEIGHT = 48  # Power BI clips a dropdown that is lower than this


def key(*parts) -> str:
    """Stable id, so converting twice gives the same files."""
    return hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:20]


def lit(value: str) -> dict:
    return {"expr": {"Literal": {"Value": value}}}


def s(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def yes(on: bool = True) -> dict:
    return lit("true" if on else "false")


def color(hex_: str) -> dict:
    return {"solid": {"color": lit(s(hex_[:7]))}}


def field_expr(f: Field, source: str | None = None) -> dict:
    ref = {"Source": source} if source else {"Entity": f.table}
    return {"Measure" if f.measure else "Column": {"Expression": {"SourceRef": ref}, "Property": f.name}}


def literal(value, kind: str) -> dict:
    if value is None:
        v = "null"
    elif kind == "string":
        v = s(value)
    elif kind == "integer":
        v = f"{int(float(value))}L"
    elif kind == "real":
        v = f"{float(value)!r}D"
    elif kind == "boolean":
        v = str(value).lower()
    else:
        v = f"datetime'{str(value).strip('#').replace(' ', 'T')}" + ("'" if len(str(value).strip("#")) > 10 else "T00:00:00'")
    return {"Literal": {"Value": v}}


def filter_definition(f: VisualFilter) -> tuple[str, dict]:
    col = field_expr(f.field, "t")

    def cmp(kind, right):
        return {"Comparison": {"ComparisonKind": kind, "Left": col, "Right": right}}
    if f.kind in ("true", "total"):
        kind, cond = "Advanced", cmp(GE, {"Literal": {"Value": "1L"}})
    elif f.kind == "range":
        parts = []
        if f.low is not None:
            parts.append(cmp(GE, literal(f.low, f.field.kind)))
        if f.high is not None:
            parts.append(cmp(LE, literal(f.high, f.field.kind)))
        kind = "Advanced"
        cond = parts[0] if len(parts) == 1 else {"And": {"Left": parts[0], "Right": parts[1]}}
    else:
        kind = "Categorical"
        cond = {"In": {"Expressions": [col], "Values": [[literal(v, f.field.kind)] for v in f.values]}}
        if f.kind == "notin":
            cond = {"Not": {"Expression": cond}}
    return kind, {"Version": 2, "From": [{"Name": "t", "Entity": f.field.table, "Type": 0}],
                  "Where": [{"Condition": cond}]}


def drawable(v: Visual) -> bool:
    """False when so much is missing that Power BI would show a broken visual."""
    need = {"tableEx": ["Values"], "pivotTable": ["Values"], "scatterChart": ["X", "Y"], "azureMap": ["Category"]}.get(v.type, ["Category", "Y"])
    return all(v.roles.get(r) for r in need)


class Report:
    def __init__(self, wb: Workbook, model: Model, visuals: dict[str, Visual], folder: Path):
        self.wb, self.m, self.visuals, self.folder = wb, model, visuals, folder
        self.images: dict[str, str] = {}
        self.pages: list[str] = []
        self.files: dict[str, dict] = {}

    def build(self) -> dict[str, dict]:
        """Return file path -> JSON for the report's definition folder."""
        placed = set()
        for d in self.wb.dashboards:
            page = self.page(d.name, d.width, d.height)
            for n, z in enumerate(d.zones):
                body = self.zone(d.name, z)
                if body:
                    self.visual(page, n, z, body)
                if z.kind == "sheet":
                    placed.add(z.name)
        for name, v in self.visuals.items():
            if name not in placed:
                page = self.page(name, 1280, 720)
                z = Zone("sheet", 20, 20, 1240, 680, name)
                self.visual(page, 0, z, self.zone(name, z))
                for n, p in enumerate(self.wb.parameters):
                    self.visual(page, n + 1, Zone("parameter", 1000, 20 + 70 * n, 260, 60), self.slicer(p))
        self.files["version.json"] = {"$schema": SCHEMAS["versionMetadata"], "version": "2.0.0"}
        self.files["pages/pages.json"] = {"$schema": SCHEMAS["pagesMetadata"], "pageOrder": self.pages,
                                          "activePageName": self.pages[0]} if self.pages else {"$schema": SCHEMAS["pagesMetadata"]}
        report = {"$schema": SCHEMAS["report"], "themeCollection": {},
                  "settings": {"useStylableVisualContainerHeader": True, "useEnhancedTooltips": True}}
        if self.images:
            report["resourcePackages"] = [{"name": "RegisteredResources", "type": "RegisteredResources", "items": [
                {"name": f, "path": f, "type": "Image"} for f in self.images.values()]}]
        self.files["report.json"] = report
        return self.files

    def page(self, name: str, w: int, h: int) -> str:
        page = key("page", name, len(self.pages))
        self.pages.append(page)
        self.files[f"pages/{page}/page.json"] = {
            "$schema": SCHEMAS["page"], "name": page, "displayName": name,
            "displayOption": "FitToPage", "height": h, "width": w}
        return page

    def visual(self, page: str, n: int, z: Zone, body: dict) -> None:
        name = key(page, n, z.kind, z.name)
        filters = body.pop("_filters", None)
        if body["visualType"] == "slicer" and z.h < SLICER_HEIGHT:
            y = max(0, z.y - (SLICER_HEIGHT - z.h) / 2)
            z = Zone(z.kind, z.x, y, z.w, SLICER_HEIGHT, z.name)
        out = {"$schema": SCHEMAS["visualContainer"], "name": name, "position": {
            "x": round(z.x, 2), "y": round(z.y, 2), "z": n * 1000, "width": round(z.w, 2),
            "height": round(z.h, 2), "tabOrder": n * 1000}, "visual": body}
        if filters:
            out["filterConfig"] = {"filters": filters}
        self.files[f"pages/{page}/visuals/{name}/visual.json"] = out

    def zone(self, page: str, z: Zone) -> dict | None:
        if z.kind == "sheet" and z.name in self.visuals:
            v = self.visuals[z.name]
            if v.status == "manual" and not drawable(v):
                return self.textbox(Zone("text", z.x, z.y, z.w, z.h, runs=[
                    TextRun(f"{v.sheet}: not converted. See MIGRATION_REPORT.md.")]))
            return self.sheet(v, z.show_title)
        if z.kind == "text":
            return self.textbox(z)
        if z.kind == "parameter" and z.name in self.wb.parameters:
            return self.slicer(z.name)
        if z.kind == "image":
            return self.image(z)
        if z.kind == "filter":
            i = z.runs[0].field if z.runs else None
            table = i and (i.ds, i.column) in self.m.names.columns and self.m.names.table_of(i.ds, i.column)
            if table and not i.special and not self.m.fields.uses_param(i.ds, i.column) and (i.ds, i.column) not in self.m.failed:
                f = Field(table, self.m.names.columns[(i.ds, i.column)], False, i.column)
                return self.slicer_for(f, None, single=False)
        return None

    # ---- visuals -------------------------------------------------------------

    def projection(self, f: Field) -> dict:
        return {"field": field_expr(f), "queryRef": f"{f.table}.{f.name}", "nativeQueryRef": f.name, "displayName": f.label}

    def sheet(self, v: Visual, show_title: bool) -> dict:
        body: dict = {"visualType": v.type}
        roles = {r: {"projections": [self.projection(f) for f in fs]} for r, fs in v.roles.items() if fs}
        if roles:
            body["query"] = {"queryState": roles}
            if v.order:
                body["query"]["sortDefinition"] = {"sort": [{"field": field_expr(f), "direction": way} for f, way in v.order], "isDefaultSort": False}
        objects: dict = {}
        if v.type == "lineChart" and v.markers:
            style = {"showMarker": yes()}
            if v.hide_line:
                style["strokeShow"] = yes(False)
            objects["lineStyles"] = [{"properties": style}]
        if v.labels:  # 1: whole numbers in the format of the measure, not shortened to thousands
            objects["labels"] = [{"properties": {"show": yes(), "labelDisplayUnits": lit("1D")}}]
        if v.type.endswith("ComboChart"):  # without a second axis, both share one scale
            objects["valueAxis"] = [{"properties": {"secShow": yes(v.second_axis)}}]
        if v.hide_category:
            objects["categoryAxis"] = [{"properties": {"show": yes(False)}}]
        if v.type in ("tableEx",) and v.fields():
            objects["total"] = [{"properties": {"totals": yes(False)}}]
        if v.type == "pivotTable":
            objects["subTotals"] = [{"properties": {"rowSubtotals": yes(False), "columnSubtotals": yes(False)}}]
        if v.type == "azureMap":
            objects["filledMap"] = [{"properties": {"show": yes(v.filled)}}]
            objects["bubbleLayer"] = [{"properties": {"show": yes(not v.filled)}}]
            objects["commonDataOptions"] = [{"properties": {"showZeros": yes(), "showNegatives": yes()}}]
        if v.ref_lines:
            for n, x in enumerate(v.ref_lines):
                value = {"expr": field_expr(x.value)} if x.total else lit(f"{x.value!r}D")
                look = {"show": yes(), "displayName": lit(s(x.label)), "value": value, "lineColor": color("#666666")}
                if x.show:
                    look |= {"dataLabelShow": yes(), "dataLabelText": lit(s(x.show))}
                objects.setdefault("xAxisReferenceLine" if x.upright else "y1AxisReferenceLine", []).append(
                    {"properties": look, "selector": {"id": str(n + 1)}})
        points = []
        for f in v.roles.get("Series", [])[:1]:
            for value, hex_ in v.colors.items():
                if value and value != "%all%":
                    points.append({"properties": {"fill": color(hex_)}, "selector": {"data": [{"scopeId": {
                        "Comparison": {"ComparisonKind": EQ, "Left": field_expr(f), "Right": literal(value, f.kind)}}}]}})
        if v.gradient:
            ends = ["#f28e2b", "#ffffff", "#4e79a7"]
            if v.gradient_reversed:
                ends.reverse()
            points.append({"properties": {"fill": {"solid": {"color": {"expr": {"FillRule": {
                "Input": field_expr(v.gradient), "FillRule": {"linearGradient3": {
                    k: {"color": {"Literal": {"Value": s(c)}}, "value": {"Literal": {"Value": x}}}
                    for k, c, x in zip(("min", "mid", "max"), ends, ("0D", "0.5D", "1D"))}}}}}}}},
                "selector": {"data": [{"dataViewWildcard": {"matchingOption": 1}}]}})
        if v.paint:
            every = {"dataViewWildcard": {"matchingOption": 1}}  # each value, not the totals
            fill = {"expr": {"FillRule": {"Input": field_expr(v.paint), "FillRule": {"linearGradient2": {
                k: {"color": {"Literal": {"Value": s(c)}}} for k, c in zip(("min", "max"), v.scale)}}}}} if v.scale else {"expr": field_expr(v.paint)}
            look = {"backColor" if v.backs else "fontColor" if v.painted else "fill": {"solid": {"color": fill}}}
            if v.painted:
                objects["values"] = [{"properties": look, "selector": {"data": [every], "metadata": f"{f.table}.{f.name}"}} for f in v.painted]
            else:
                points.append({"properties": look, "selector": {"data": [every]}})
        if points:
            objects["dataPoint"] = points
        if objects:
            body["objects"] = objects
        title: dict = {"show": yes(bool(show_title and (v.title or v.title_measure)))}
        if v.title_measure:
            title["text"] = {"expr": field_expr(v.title_measure)}
        elif v.title:
            title["text"] = lit(s(v.title))
        title["titleWrap"] = yes()
        if v.title_style:
            if v.title_style.size:
                title["fontSize"] = lit(f"{v.title_style.size:g}D")
            if v.title_style.bold:
                title["bold"] = yes()
            if v.title_style.color:
                title["fontColor"] = color(v.title_style.color)
        body["visualContainerObjects"] = {"title": [{"properties": title}]}
        filters = []
        for n, f in enumerate(v.filters):
            kind, definition = filter_definition(f)
            filters.append({"name": key(v.sheet, n, f.field.name), "field": field_expr(f.field), "type": kind,
                            "filter": definition, "howCreated": "User"})
        if filters:
            body["_filters"] = filters
        return body

    def slicer(self, p: str) -> dict:
        param = self.wb.parameters[p]
        name = self.m.by_key[("param", p)]
        f = Field(self.m.names.param_tables[p], name, False, param.caption, param.datatype)
        if param.by_name:
            f = Field(f.table, self.m.by_key[("param name", p)], False, param.caption, "string")
            return self.slicer_for(f, param.shown(param.value), single=True)
        return self.slicer_for(f, param.value, single=True)

    def slicer_for(self, f: Field, value: str | None, single: bool) -> dict:
        objects = {"data": [{"properties": {"mode": lit("'Dropdown'")}}],
                   "selection": [{"properties": {"singleSelect": yes(single)}}],
                   "header": [{"properties": {"show": yes(not single)}}]}
        if value is not None:
            _, definition = filter_definition(VisualFilter(f, "in", [value]))
            objects["general"] = [{"properties": {"filter": {"filter": definition}}}]
        return {"visualType": "slicer", "query": {"queryState": {"Values": {"projections": [
            {**self.projection(f), "active": True}]}}}, "objects": objects,
            "visualContainerObjects": {"title": [{"properties": {"show": yes(False)}}]}}

    def textbox(self, z: Zone) -> dict:
        paragraphs, runs = [], []
        for r in z.runs:
            value = r.text
            if r.field:
                p = self.wb.parameters.get(r.field.column) if r.field.ds == "Parameters" else None
                value = p.value if p else ""
            for i, part in enumerate(value.split("\n")):
                if i:
                    paragraphs.append({"textRuns": runs or [{"value": ""}]})
                    runs = []
                if part:
                    style = {}
                    if r.bold:
                        style["fontWeight"] = "bold"
                    if r.size:
                        style["fontSize"] = f"{r.size:g}pt"
                    if r.color:
                        style["color"] = r.color
                    if r.font:
                        style["fontFamily"] = r.font
                    runs.append({"value": part, "textStyle": style} if style else {"value": part})
        if runs or not paragraphs:
            paragraphs.append({"textRuns": runs or [{"value": ""}]})
        return {"visualType": "textbox", "objects": {"general": [{"properties": {"paragraphs": paragraphs}}]},
                "visualContainerObjects": {"padding": [{"properties": {side: lit("0D") for side in ("top", "bottom", "left", "right")}}]}}

    def image(self, z: Zone) -> dict | None:
        src = locate(self.wb.root, z.name)
        if src is None:
            return None
        if z.name not in self.images:
            file = f"{src.stem.replace(' ', '_')}_{key(z.name)[:8]}{src.suffix.lower()}"
            target = self.folder / "StaticResources" / "RegisteredResources"
            target.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src, target / file)
            self.images[z.name] = file
        return {"visualType": "image", "objects": {"general": [{"properties": {"imageUrl": {"expr": {
            "ResourcePackageItem": {"PackageName": "RegisteredResources", "PackageType": 1,
                                    "ItemName": self.images[z.name]}}}}}]}}
