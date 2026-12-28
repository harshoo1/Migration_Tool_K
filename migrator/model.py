"""Plain data classes shared by the reader and the writers."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Issue:
    """Something the person must know about. level: info, check, manual."""

    level: str
    where: str
    message: str


@dataclass
class Column:
    name: str  # Tableau's internal name, without brackets
    caption: str
    datatype: str = "string"
    role: str = "dimension"
    formula: str | None = None
    calc_class: str | None = None  # tableau, categorical-bin, bin, ...
    group_source: str | None = None
    groups: list[tuple[str, list[str]]] = field(default_factory=list)
    bin_size: str | None = None
    bin_peg: str | None = None
    aliases: dict[str, str] = field(default_factory=dict)
    fmt: str | None = None
    remote: str | None = None  # column name in the data file

    @property
    def is_calc(self) -> bool:
        return self.calc_class is not None


@dataclass
class Parameter:
    name: str
    caption: str
    datatype: str
    value: str
    domain: str = "any"  # list, range, any
    members: list[str] = field(default_factory=list)
    range_min: str | None = None
    range_max: str | None = None
    range_step: str | None = None


@dataclass
class DataSource:
    id: str
    caption: str
    columns: dict[str, Column] = field(default_factory=dict)
    connection: str = ""  # excel-direct, sqlserver, ...
    extract_file: str | None = None  # path inside the package
    tables: list[str] = field(default_factory=list)
    filters: list[Filter] = field(default_factory=list)


@dataclass(frozen=True)
class Instance:
    """One field as used on a sheet: a column plus an aggregation or date part."""

    ds: str
    column: str
    derivation: str = "None"
    type: str = "nominal"
    table_calc: bool = False
    special: str | None = None  # measure_names, measure_values, generated


@dataclass
class Filter:
    field: Instance
    kind: str  # all, in, notin, range, unsupported
    values: list[str | None] = field(default_factory=list)
    low: str | None = None
    high: str | None = None
    detail: str = ""


@dataclass
class TextRun:
    text: str = ""
    field: Instance | None = None
    bold: bool = False
    size: float | None = None
    color: str | None = None
    font: str | None = None


@dataclass
class Worksheet:
    name: str
    datasources: list[str]
    rows: list[Instance]
    cols: list[Instance]
    marks: list[str]
    encodings: list[tuple[str, Instance]]
    filters: list[Filter]
    title: list[TextRun] | None
    folded: bool = False
    ref_lines: list[dict] = field(default_factory=list)
    colors: dict[str, dict[str, str]] = field(default_factory=dict)
    gradient: dict | None = None


@dataclass
class Zone:
    kind: str  # sheet, text, image, parameter, filter, legend, web, other
    x: float
    y: float
    w: float
    h: float
    name: str = ""
    runs: list[TextRun] = field(default_factory=list)
    show_title: bool = True


@dataclass
class Dashboard:
    name: str
    width: int
    height: int
    zones: list[Zone]


@dataclass
class Workbook:
    name: str
    version: str
    root: Path
    datasources: dict[str, DataSource]
    parameters: dict[str, Parameter]
    worksheets: list[Worksheet]
    dashboards: list[Dashboard]
    issues: list[Issue]
    url_columns: list[tuple[str, str]] = field(default_factory=list)
