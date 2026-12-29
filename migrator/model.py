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
    bin_param: str | None = None  # parameter that sets the bin size
    sorted: bool = False  # has its own default order
    aliases: dict[str, str] = field(default_factory=dict)
    fmt: str | None = None
    remote: str | None = None  # column name in the data file
    table: str = ""  # id of the related table it belongs to, when there are several
    geo: str = ""  # kind of place it holds: Country, State, City, ...
    parent: str = ""  # name of the physical table it was read from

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
    labels: dict[str, str] = field(default_factory=dict)  # stored value -> the name Tableau shows for it
    range_min: str | None = None
    range_max: str | None = None
    range_step: str | None = None

    def shown(self, value: str) -> str:
        return self.labels.get(value, value.strip("#"))

    @property
    def by_name(self) -> bool:
        """True if the reader can pick a value by its display name. Two values with the same name cannot be told apart."""
        names = [self.shown(v).lower().rstrip() for v in dict.fromkeys([*self.members, self.value])]
        return self.domain == "list" and bool(self.labels) and len(set(names)) == len(names)


@dataclass
class Table:
    """One of several related tables in a data source."""

    id: str
    caption: str
    relation: object = None  # XML describing the file or join behind it
    stored: str | None = None  # table name inside the extract


@dataclass
class Relation:
    """Tables related by equal keys. Each pair is (left formula, right formula)."""

    left: str
    right: str
    pairs: list[tuple[str, str]]
    all_match: bool = False  # Tableau was told every row has a match
    left_unique: bool = False
    right_unique: bool = False


@dataclass
class DataSource:
    id: str
    caption: str
    columns: dict[str, Column] = field(default_factory=dict)
    connection: str = ""  # excel-direct, sqlserver, ...
    extract_file: str | None = None  # path inside the package
    tables: list[str] = field(default_factory=list)
    filters: list[Filter] = field(default_factory=list)
    related: dict[str, Table] = field(default_factory=dict)  # filled only when there are several
    relations: list[Relation] = field(default_factory=list)
    relation: object = None  # XML of the file or join, when there is one table
    files: dict[str, dict] = field(default_factory=dict)  # connection name -> its settings
    week_start: str = ""  # first day of the week, such as monday. Empty if the workbook does not say
    problem: str = ""  # why every sheet on this source would show wrong numbers

    @property
    def table_ids(self) -> list[str]:
        return list(self.related) or [""]


@dataclass(frozen=True)
class TableCalc:
    """A quick table calculation, such as percent of total."""

    kind: str  # PctTotal, CumTotal, CumPct (the percent of the total of a running total), WindowTotal, Difference, PctDiff, Rank, or Typed for a formula
    direction: str  # Rows (across), Columns (down), Table, Field, ...
    along: tuple[str, ...] = ()  # names of the fields it runs along, for direction Field
    fn: str = "Sum"  # what a moving calculation does: Sum, Avg, Min, Max
    window: tuple[int, int] = (0, 0)  # first and last row of a moving calculation, or the row to compare with
    whole: bool = False  # empty until the window has all its rows
    rank: str = ""  # such as "Competition,Descending"


@dataclass(frozen=True)
class Instance:
    """One field as used on a sheet: a column plus an aggregation or date part."""

    ds: str
    column: str
    derivation: str = "None"
    type: str = "nominal"
    table_calc: bool = False
    calc: TableCalc | None = None  # filled when the table calculation is one we know
    special: str | None = None  # measure_names, measure_values, generated


@dataclass
class Period:
    """Whole periods around a day, such as the last 3 months: first -2, last 0."""

    part: str  # year, quarter, month, week or day
    first: int
    last: int
    anchor: str | None  # the day as 2015-05-30, or None for today
    whole: bool  # the current period to its end, not only to the day
    null: bool  # empty dates stay


@dataclass
class Filter:
    field: Instance
    kind: str  # all, in, notin, range, notrange, test (a formula that must be true), top, relative, unsupported
    values: list[str | None] = field(default_factory=list)
    low: str | None = None
    high: str | None = None
    detail: str = ""
    period: Period | None = None  # for kind relative
    test: str = ""  # the formula, for kind test
    top: tuple[str, str, bool] | None = None  # (how many, formula they are ordered by, True for the smallest), for kind top
    context: bool = False
    hidden: bool = False  # Tableau's Hide: not shown, but calculations still count it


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
    sorted: bool = False
    ref_lines: list[dict] = field(default_factory=list)
    colors: dict[str, dict[str, str]] = field(default_factory=dict)
    gradient: dict | None = None
    scales: list[tuple[Instance, dict, str, list[str]]] = field(default_factory=list)  # colours that follow a number: (field, settings, kind of palette, its colours)
    beside_text: set[Instance] = field(default_factory=set)  # fields on the same marks as a written number
    labels: str = ""  # numbers or text written on the marks: all of them, some, or none
    own_colors: bool = False  # words of a label have a colour of their own
    has_map: bool = False  # Tableau draws a map behind the marks
    defined: dict[str, Instance] = field(default_factory=dict)  # [data source].[Tableau's name] -> the field, with its table calculation
    names: dict[Instance, str] = field(default_factory=dict)  # Tableau's name for each field used
    axis_marks: list[tuple[Instance, str]] = field(default_factory=list)  # (the number on an axis, its kind of mark), for sheets with several
    uneven: set[Instance] = field(default_factory=set)  # fields on the marks of some axes, but not of all
    orders: list[tuple[Instance, list[str]]] = field(default_factory=list)  # values of a field in the order set by hand
    total_orders: list[tuple[Instance, str, Instance]] = field(default_factory=list)  # (field, ASC or DESC, the total it is sorted by)
    sorts: list[tuple[Instance, str, str]] = field(default_factory=list)  # every sort set on a field: (field, its kind, ASC or DESC)
    same_scale: bool = False  # Tableau keeps its two axes at the same scale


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
    # Fields that link two data sources: (source, target, [((column, derivation), (column, derivation))])
    blends: list[tuple[str, str, list]] = field(default_factory=list)
    url_columns: list[tuple[str, str]] = field(default_factory=list)
