"""
grounding.py — Trace every figure in the report back to the source document.

A model can copy a number and swap its unit, fill a missing year from memory, or
print one line item's figure under another's name. None of that looks wrong on the
page. Here each figure has to be one of:

  * printed in the document, in the same unit or an equivalent one, and not only
    under a different line item or period, or
  * recomputed by validator.py (growth rates, margins, implied return).

Anything else is blanked (tables, charts) or taken out of the sentence (bullets)
and listed in Data Verification as "not in source".

Short figures need more care than long ones. "1,701.9" can hardly turn up by
chance; "26.0" and "1,000" can. So a figure must be the same kind of number as its
source (the deck's 26.1% does not vouch for an EPS of 26.0), one of three digits
or fewer must match exactly rather than within one unit of its last decimal, and
in a table a short or round one must sit on a page that names the row's metric.
"""
import bisect
import collections
import functools
import itertools
import logging
import re
import unicodedata
from typing import Dict, FrozenSet, List, NamedTuple, Optional, Set, Tuple

from page_layout import PERIOD

log = logging.getLogger("grounding")

NOT_IN_SOURCE = "not in source"
WRONG_ITEM = "wrong line item"
WRONG_PERIOD = "wrong period"
REMOVED = "[not in source]"        # stands in for a figure a sentence cannot do without

# ---------------------------------------------------------------- reading figures

_SCALES = {"thousand": 1e3, "lakh": 1e5, "lac": 1e5, "mn": 1e6, "mln": 1e6, "million": 1e6,
           "crore": 1e7, "cr": 1e7, "bn": 1e9, "billion": 1e9, "tn": 1e12, "trn": 1e12,
           "trillion": 1e12, "lakh crore": 1e12, "thousand crore": 1e10}
_SCALE = r"(?:(?:lakh|thousand)\s+crore|lakh|lac|crore|million|mln|mn|billion|bn|trillion|trn|tn|thousand|cr)s?"
_CURRENCY = r"(?:₹|Rs\.?|INR|US\$|USD|\$|€|EUR|£|GBP)"
_NUMBER = r"\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?"
_FIGURE_RE = re.compile(
    rf"(?P<cur>{_CURRENCY})?\s?(?P<sign>[(+\-−]{{0,2}})"
    rf"(?:(?<=Rs\.)|(?<=Rs)|(?<=INR)|(?<=USD)|(?<![\w.,]))(?<![A-Za-z]-)(?P<num>{_NUMBER})(?![\d]|[.,]\d)"
    rf"\)?\s?(?P<unit>%|(?i:per\s?cent|bps|basis\s+points?|{_SCALE})\b|x\b|[kMG]Wh?\b|[MB]Us?\b)?")
_PAGE_UNIT_RE = re.compile(rf"(?P<cur>{_CURRENCY})\s*(?:in\s+)?(?P<a>{_SCALE})\b"
                           rf"|\bin\s+(?P<b>{_SCALE})\b", re.I)
_POWER = {"kW": ("W", 1e3), "MW": ("W", 1e6), "GW": ("W", 1e9), "kWh": ("units", 1), "MWh": ("units", 1e3),
          "GWh": ("units", 1e6), "MU": ("units", 1e6), "BU": ("units", 1e9)}

# Digits that name something rather than measure it.
_MONTH = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*"
_NAME_RE = re.compile(
    rf"(?<![\w,.])(?:{PERIOD}(?:\s?[-–]\s?\d{{2,4}})?"
    rf"|\d{{1,2}}(?:st|nd|rd|th)?\s+{_MONTH}(?:[\s,'’]*\d{{2,4}})?"
    rf"|{_MONTH}\s+\d{{1,2}}(?:st|nd|rd|th)?(?:,?\s*\d{{4}})?"
    r"|(?:Stage|Tier|Phase|Unit|Level|Scope|Ind\s?AS|Regulation|Section|Note)[\s-]*\d+"
    r"|\d+\+?\s?DPD|DPD\s?\d+\+?|24\s?[x/]\s?7)(?![\w]|[.,]\d)", re.I)
_APPROX_RE = re.compile(r"(?:~|\b(?:about|around|nearly|almost|over|above|approximately|more than|c\.))\s*"
                        rf"{_CURRENCY}?\s*$", re.I)


class Figure(NamedTuple):
    start: int
    end: int
    text: str                   # as printed, unit included
    value: float                # magnitude; the sign is a matter of presentation
    decimals: int
    digits: int                 # significant digits
    kind: str                   # "%", "bps", "x", "W", "units" or "" for money and counts
    scale: Optional[float]      # 1e7 for crore; None when no unit is printed
    currency: str               # "INR", "USD", ... or ""

    @property
    def step(self) -> float:
        return 10.0 ** -self.decimals

    @property
    def is_common(self) -> bool:
        """Short or round enough to turn up in a document by chance."""
        return len(f"{self.value:.{self.decimals}f}".replace(".", "").strip("0")) <= 3


def _currency(symbol: Optional[str]) -> str:
    symbol = (symbol or "").upper().rstrip(".")
    return {"₹": "INR", "RS": "INR", "US$": "USD", "$": "USD", "€": "EUR", "£": "GBP"}.get(symbol, symbol)


def _scale(word: str) -> float:
    return _SCALES[re.sub(r"\s+", " ", word.lower()).rstrip("s")]


def _figure(m) -> Figure:
    num, unit = m.group("num").replace(",", ""), m.group("unit") or ""
    whole, _, frac = num.partition(".")
    kind, scale = "", None
    if unit == "%" or unit.lower().startswith("per"):
        kind = "%"
    elif unit.lower().startswith(("bps", "basis")):
        kind = "bps"
    elif unit == "x":
        kind = "x"
    elif unit in _POWER or unit.rstrip("s") in _POWER:
        kind, scale = _POWER.get(unit) or _POWER[unit.rstrip("s")]
    elif unit:
        scale = _scale(unit)
    return Figure(m.start(), m.end(), m.group().strip(" ()"), float(num), len(frac),
                  len((whole + frac).lstrip("0")), kind, scale, _currency(m.group("cur")))


def figures_in(text: str) -> List[Figure]:
    """Every measured quantity in ``text``. Periods, dates and names such as
    "Stage 3" are skipped."""
    masked = _NAME_RE.sub(lambda m: "\0" * len(m.group()), text)
    return [_figure(m) for m in _FIGURE_RE.finditer(masked)]


# ------------------------------------------------------------------- line items

# Most specific first: once a phrase is recognised, later patterns no longer see it.
_ITEMS = [(name, re.compile(pattern)) for name, pattern in (
    ("EBITDA margin", r"ebitda\s*margins?"),
    ("gross margin", r"gross\s*(?:profit\s*)?margins?"),
    ("EBIT margin", r"(?:ebit|operating)\s*margins?"),
    ("PAT margin", r"(?:\bpat|net\s*(?:profit|income))\s*margins?"),
    ("net interest margin", r"net\s*interest\s*margins?|\bnims?\b"),
    ("return on assets", r"\bro[at]a?\b|(?:returns?|profit\s*after\s*tax)\s*on\s*(?:average\s*)?(?:total\s*)?assets"),
    ("return on equity", r"\broe\b|(?:returns?|profit\s*after\s*tax)\s*on\s*(?:average\s*)?(?:equity|net\s*worth)"),
    ("return on capital", r"\broce\b|\broic\b|return\s*on\s*(?:average\s*)?(?:invested\s*)?capital"),
    ("provision coverage", r"provision(?:ing)?\s*coverage|\bpcr\b"),
    ("cost of borrowing", r"cost\s*of\s*(?:debt|borrowings?|funds?)|\bcob\b"),
    ("cost to income", r"cost\s*-?\s*to\s*-?\s*income"),
    ("capital adequacy", r"\bcrar\b|\bcar\b|capital\s*adequacy|\bcet\b"),
    ("gross NPA", r"gross\s*(?:npas?|stage\s*3)|\bgnpas?\b"),
    ("net NPA", r"net\s*(?:npas?|stage\s*3)|\bnnpas?\b"),
    ("debt to equity", r"(?:debt|\bnd)\s*(?:/|-?\s*to\s*-?)\s*equity|\bd\s*/\s*e\b|\bgearing\b"),
    ("debt to EBITDA", r"(?:debt|\bnd)\s*(?:/|-?\s*to\s*-?)\s*(?:\w+\s*){0,2}ebitda"),
    ("P/E", r"\bp\s*/\s*e\b|price\s*-?to\s*-?earnings"),
    ("P/B", r"\bp\s*/\s*b\b|price\s*-?to\s*-?book"),
    ("EV/EBITDA", r"\bev\s*/\s*ebitda"),
    ("EV/Sales", r"\bev\s*/\s*sales"),
    ("free cash flow", r"free\s*cash\s*flows?|\bfcf\b"),
    ("operating cash flow", r"operating\s*cash\s*flows?|\bcfo\b|cash\s*(?:flows?\s*)?(?:from|generated\s*(?:from|by)"
                            r"|provided\s*by|used\s*in)\s*(?:/?\s*\(?used\s*in\)?\s*)?operati\w+(?:\s*activities)?"),
    ("cost of sales", r"cost\s*of\s*(?:sales|revenues?|goods\s*sold|services)|\bcogs\b"),
    ("SG&A", r"\bsg\s*&\s*a\b|selling,?\s*general"),
    ("EPS", r"\beps\b|earnings?\s*per\s*share"),
    ("book value", r"book\s*value|\bbvps\b"),
    ("net interest income", r"net\s*interest\s*income|\bnii\b"),
    ("net total income", r"net\s*total\s*income"),
    ("other income", r"other\s*income|non\s*-?\s*interest\s*income|income\s*other\s*than"),
    ("total income", r"total\s*(?:income|revenues?)"),
    ("income from operations", r"(?:income|revenues?)\s*from\s*operations?|operating\s*revenues?|net\s*sales"),
    ("revenue", r"\brevenues?\b|\bsales\b|\bturnover\b|\btop\s*-?line\b"),
    ("EBITDA", r"\bebi(?:td|dt)a\b"),
    ("EBIT", r"\bebit\b"),
    ("gross profit", r"gross\s*profits?"),
    ("cash PAT", r"cash\s*(?:pat\b|profits?\s*after\s*tax)"),
    ("profit before tax", r"\bpbt\b|profits?\s*before\s*tax|pre\s*-?\s*tax\s*(?:profits?|income)"),
    ("profit after tax", r"\bpat\b|(?:net\s*)?profits?\s*after\s*tax|net\s*(?:profits?|income)\b|\bbottom\s*-?line\b"
                         r"|profits?\s*(?:for\s*the\s*(?:period|quarter|year)|attributable)"),
    ("operating profit", r"\bppop\b|operating\s*profits?|pre\s*-?\s*provision"),
    ("finance cost", r"finance\s*costs?|interest\s*(?:expenses?|costs?)"),
    ("depreciation", r"depreciation"),
    ("operating expenses", r"operating\s*(?:expenses?|costs?)|\bopex\b"),
    ("provisions", r"\bprovisions?\b|credit\s*costs?"),
    ("AUM", r"\baum\b|assets?\s*under\s*management"),
    ("disbursement", r"\bdisburs\w*"),
    ("deposits", r"\bdeposits?\b"),
    ("net debt", r"net\s*debt\b"),
    ("borrowings", r"\bborrowings?\b|\bdebt\b"),
    ("loans", r"\badvances\b|\bloans?\b"),
    ("net worth", r"net\s*worth|share\s*holders?['’]?\s*(?:funds?|equity)|\bequity\b"),
    ("total assets", r"total\s*assets"),
    ("capex", r"\bcapex\b|capital\s*expenditure"),
    ("capacity", r"\bcapacity\b"),
    ("generation", r"\bgeneration\b"),
    ("tax", r"\btax(?:es|ation)?\b"),
)]
_STOP_WORDS = {"and", "of", "the", "for", "in", "rs", "total", "less", "add", "net"}
_REVENUE = {"total income", "income from operations", "revenue"}
_FLOWS = _REVENUE | {"net interest income", "net total income", "other income", "EBITDA", "EBIT", "cash PAT", "gross profit",
                     "profit before tax", "profit after tax", "operating profit", "finance cost", "depreciation",
                     "operating expenses", "cost of sales", "SG&A", "tax", "provisions", "disbursement",
                     "capex", "generation", "EPS", "free cash flow", "operating cash flow"}
_PER_SHARE = {"EPS", "book value"}
_RATIOS = {"EBITDA margin", "gross margin", "EBIT margin", "PAT margin", "net interest margin", "return on assets",
           "return on equity", "return on capital", "provision coverage", "cost of borrowing", "cost to income",
           "capital adequacy",
           "gross NPA", "net NPA"}
_MULTIPLES = {"P/E", "P/B", "EV/EBITDA", "EV/Sales", "debt to equity", "debt to EBITDA"}


class Label(NamedTuple):
    items: FrozenSet[str]       # line items it names, e.g. {"profit after tax"}
    key: FrozenSet[str]         # those, plus the words this vocabulary does not know
    words: FrozenSet[str]       # all its words


def _words(text: str) -> FrozenSet[str]:
    return frozenset(w.rstrip("s") for w in re.findall(r"[a-z]{2,}", text) if w not in _STOP_WORDS)


@functools.lru_cache(maxsize=2048)          # every cell of a row asks about the same label
def read_label(text: str) -> Label:
    """What a row label or a sentence is about. "PAT" and "Profit after tax" have
    the same key; "Average deposits" and "Deposits" do not."""
    text = unicodedata.normalize("NFKC", text).lower()
    text = re.sub(r"(?<=[a-z])\d{1,2}(?:,\d)*(?![\w.])", "", text)      # "EPS2": a footnote mark
    rest, found = text, set()
    for name, pattern in _ITEMS:
        rest, hits = pattern.subn(" | ", rest)
        if hits:
            found.add(name)
    unknown = _words(re.sub(r"\([^()]*\)", " ", rest))
    return Label(frozenset(found), frozenset(found) | unknown, _words(text))


def line_items(text: str) -> FrozenSet[str]:
    """The financial line items a label or sentence names."""
    return read_label(text).items


def _same_item(a: Set[str], b: Set[str]) -> bool:
    if a & b or {"EBITDA", "operating profit"} <= a | b:    # industrials use both names
        return True
    # "Revenue" can mean either of its two forms, but those are not each other.
    return bool(a & _REVENUE and b & _REVENUE and "revenue" in a | b)


_FISCAL_RE = re.compile(r"(?:(?P<q>Q[1-4]|[1-4]Q)|(?P<h>H[12]|[12]H)|(?P<m>[369]M))?(?P<fy>FY)?(?:20)?(?P<year>\d\d)[AE]?")
_DATE_RE = re.compile(r"(?P<month>[A-Z]{3})[A-Z]*(?:\d{1,2})?(?:20)?(?P<year>\d\d)")
_MONTHS = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")


def _period(text: str) -> Optional[Tuple[str, str, str]]:
    """("fiscal", "2Q", "27") for "Q2FY27", ("date", "MAR", "25") for "Mar 31, 2025"."""
    text = re.sub(r"[\s'’\-.,]", "", str(text)).upper()
    m = _FISCAL_RE.fullmatch(text)
    if m and (m["fy"] or m["q"] or m["h"] or m["m"]):
        return "fiscal", "".join(sorted(m["q"] or m["h"] or m["m"] or "FY")), m["year"]
    m = _DATE_RE.fullmatch(text)
    return ("date", m["month"], m["year"]) if m else None


def comparable_periods(labels) -> List[List[int]]:
    """Positions of the labels that name periods of one length, oldest first: one
    list per length, in the order the lengths first appear. ``["Q2FY26", "Q2FY25",
    "FY25", "YoY"]`` gives ``[[1, 0], [2]]``. Labels that name no period are left out."""
    groups: Dict[Tuple[str, str], List[tuple]] = {}
    for i, label in enumerate(labels):
        period = _period(label)
        if not period:
            continue
        system, part, year = period
        if system == "date":
            if part not in _MONTHS:
                continue
            length, at = "", _MONTHS.index(part)
        elif part[1] in "QH":
            length, at = part[1], int(part[0])
        else:                                       # "FY", or "6M" and "9M", which differ in length
            length, at = part, 0
        groups.setdefault((system, length), []).append((int(year), at, i))
    return [[i for _, _, i in sorted(group)] for group in groups.values()]


# Periods that end on the same day: a balance sheet for one is right for the other.
_SAME_END = {"4Q": "FY", "2H": "FY", "1H": "2Q", "6M": "2Q", "9M": "3Q", "3M": "1Q"}


def _clash(ours: str, theirs: str, items: FrozenSet[str]) -> Optional[bool]:
    """Do two period labels differ? None when that cannot be told."""
    a, b = _period(ours), _period(theirs)
    if not a or not b or a[0] != b[0]:
        return None
    if items & _FLOWS:
        return a != b
    return (_SAME_END.get(a[1], a[1]), a[2]) != (_SAME_END.get(b[1], b[1]), b[2])


# --------------------------------------------------------------------- the source

class _SourceFigure(NamedTuple):
    figure: Figure
    page: int
    items: FrozenSet[str]       # line items named by the label next to it
    label: str
    row: FrozenSet[str]         # the label's key, if it is a table row's
    period: str                 # its column header or chart label, "" when unknown
    line: int


_COLUMN_GAP_RE = re.compile(r" {3,}|\s*\t\s*")         # page_layout.COLUMN_GAP, or the tabs in a .txt
_MAX_COLUMNS = 80                       # wider than any table: a file without line breaks
_MAX_NUMBERS = 500_000                  # about 200 MB of index; a 59-page deck has 4,000
_CHART_POINT_RE = re.compile(rf"({PERIOD}): ")
_HEADER_CELL_RE = re.compile(rf"({PERIOD})(?:\s*[#*^†‡]+|[1-9¹²³⁴⁵⁶⁷⁸⁹])?")        # with or without a note mark


def _header_periods(cells: List[str]) -> List[str]:
    """["Q2FY27", "Q2FY26", ""] for "Particulars   Q2FY27   Q2FY26   YoY", or []
    for a line that names no period."""
    matches = [_HEADER_CELL_RE.fullmatch(c) for c in cells]
    first = next((i for i, m in enumerate(matches) if m), len(cells))
    return [m.group(1) if m else "" for m in matches[first:]]


def _row_periods(cells: List[str], figures: List[List[Figure]], header: List[str]) -> List[str]:
    """The period above each cell of a table row, or blanks where that is not certain."""
    periods = [""] * len(cells)
    columns = [i for i, c in enumerate(cells) if _is_values(c)]
    if not header or not columns:
        return periods
    if len(cells) - columns[0] == len(header):
        periods[columns[0]:] = header
    elif not any(_is_missing(cells[i]) for i in columns):       # growth columns left blank?
        amounts = [i for i in columns if figures[i] and figures[i][0].kind not in ("%", "bps")] or columns
        named = [p for p in header if p]
        if len(amounts) == len(named):
            for i, period in zip(amounts, named):
                periods[i] = period
    return periods


def _is_values(cell: str) -> bool:
    return bool(cell) and not re.search(r"[A-Za-z]{3}", _FIGURE_RE.sub("", cell))


def _label_for(cells: List[str], i: int) -> str:
    """The text a figure in ``cells[i]`` belongs to: its own cell in a sentence,
    otherwise the nearest text to its left ("Total income   5,670"), or to its
    right when the label is in the middle of the table. A period in between
    ("Jun'26   45.3%") means the figure belongs to another block."""
    if not _is_values(cells[i]):
        return cells[i]
    if len(cells) > _MAX_COLUMNS:
        return ""
    for step in (-1, 1):
        j = i + step
        while 0 <= j < len(cells) and _is_values(cells[j]) and not _NAME_RE.fullmatch(cells[j]):
            j += step
        if 0 <= j < len(cells):
            return "" if _NAME_RE.fullmatch(cells[j]) else cells[j]
    return ""


class Source:
    """The document text, indexed by the figures printed in it."""

    def __init__(self, text: str):
        self.figures: List[_SourceFigure] = []
        self.page_labels: Dict[int, Label] = {}
        self.page_units: Dict[int, Set[Tuple[str, float]]] = {}
        self.page_percent: Dict[int, bool] = {}
        self.rows: List[Tuple[int, str, List[Figure]]] = []
        self.lines: Dict[int, List[_SourceFigure]] = collections.defaultdict(list)
        self.row_cells: Dict[FrozenSet[str], List[_SourceFigure]] = collections.defaultdict(list)
        self._line = 0
        beyond = next(itertools.islice(re.finditer(r"\d+", text), _MAX_NUMBERS, None), None)
        if beyond:
            log.warning("over %d numbers in the document: checking against the first ones only", _MAX_NUMBERS)
            text = text[:beyond.start()]
        parts = re.split(r"\n?--- page (\d+) ---\n?", text)
        self._pages = [(0, parts[0])] + [(int(n), body) for n, body in zip(parts[1::2], parts[2::2])]
        for page, body in self._pages:
            self._index_page(page, body)
        self._order = sorted(range(len(self.figures)), key=lambda i: self.figures[i].figure.value)
        self._values = [self.figures[i].figure.value for i in self._order]
        self._scales = {f.figure.scale for f in self.figures if f.figure.scale}
        self._scales |= {scale for units in self.page_units.values() for _, scale in units} | {1.0}

    def _index_page(self, page: int, body: str) -> None:
        self.page_labels[page] = read_label(body)
        self.page_percent[page] = bool(re.search(r"%|per\s?cent", body, re.I))
        self.page_units[page] = {(_currency(m.group("cur")), _scale(m.group("a") or m.group("b")))
                                 for m in _PAGE_UNIT_RE.finditer(body)}
        header: List[str] = []
        for line in body.split("\n"):
            cells = [c.strip() for c in _COLUMN_GAP_RE.split(line.strip())]
            figures = [figures_in(c) for c in cells]
            if len(cells) > 1 and not any(figures) and not any(_is_missing(c) for c in cells):
                header = _header_periods(cells)         # or the end of the table above
                continue
            row = []
            self._line += 1
            for i, (cell, found, period) in enumerate(zip(cells, figures, _row_periods(cells, figures, header))):
                if not found:
                    continue
                point = _CHART_POINT_RE.match(cell)
                text = "" if point else _label_for(cells, i)
                label = read_label(text)
                key = label.key if _is_values(cell) else frozenset()
                for f in found:
                    src = _SourceFigure(f, page, label.items, text, key, point.group(1) if point else period,
                                        self._line)
                    self.figures.append(src)
                    self.lines[self._line].append(src)
                    if key:
                        self.row_cells[key].append(src)
                row += found
            if row and not _is_values(cells[0]):
                self.rows.append((page, cells[0], row))

    def pages_with(self, pattern: str) -> Set[int]:
        return {page for page, body in self._pages if re.search(pattern, body, re.I)}

    def has_row(self, key: FrozenSet[str], page: Optional[int] = None) -> bool:
        """Does the document (or one page) print a table row with this label?"""
        return any(page is None or s.page == page for s in self.row_cells.get(key, ()))

    # ---- matching

    def _near(self, low: float, high: float):
        for k in range(bisect.bisect_left(self._values, low), bisect.bisect_right(self._values, high)):
            yield self.figures[self._order[k]]

    def find(self, fig: Figure, loose: bool = False, implied: Optional[Tuple[str, float]] = None,
             approx: bool = False) -> List[_SourceFigure]:
        """Source figures that vouch for ``fig``.

        ``implied`` is the unit of the table a bare cell sits in. ``loose``
        accepts any kind of number, for cells whose label does not say.
        """
        slack = 0.05 * fig.value if approx else 0.0
        found = []
        for source_scale in self._scales:
            own = fig.scale or (implied[1] if implied else None)
            for ratio in {1.0, (own or 1.0) / source_scale}:
                target, reach = fig.value * ratio, max(fig.step * ratio, slack * ratio) * 1.0001
                for src in self._near(target - reach, target + reach):
                    if (self._compatible(fig, src, ratio, loose, implied)
                            and (_close(fig, src.figure, ratio)
                                 or slack and abs(src.figure.value / ratio - fig.value) <= slack)):
                        found.append(src)
        return list(dict.fromkeys(found))

    def _compatible(self, fig: Figure, src: _SourceFigure, ratio: float, loose: bool, implied) -> bool:
        """Can a source figure ``ratio`` times as large be the same quantity as ``fig``?"""
        s = src.figure
        if fig.kind != s.kind:
            if loose or (fig.kind == "%" and not s.kind and s.scale is None):
                return ratio == 1.0 and (loose or self.page_percent[src.page])
            return ratio == 1.0 and fig.kind in ("x", "W", "units") and not s.kind and s.scale is None
        if fig.kind in ("%", "bps", "x"):
            return ratio == 1.0
        if fig.currency and s.currency and fig.currency != s.currency:
            return False

        own = fig.scale or (implied[1] if implied else None)
        if s.scale:                                     # "₹1,705 crore": the unit is explicit
            if own is None:
                return ratio == 1.0 and not fig.currency
            return _is_ratio(ratio, own / s.scale)
        page_units = self.page_units[src.page]
        units = {scale for cur, scale in page_units if not (cur and fig.currency and cur != fig.currency)}
        if page_units and not units:
            return False                                # a USD table, a rupee figure
        if own and any(_is_ratio(ratio, own / scale) for scale in units):
            return True                                 # a table cell, in its page's unit
        return ratio == 1.0 and (fig.scale is None or not units)


def _is_ratio(a: float, b: float) -> bool:
    return abs(a / b - 1) < 1e-9


def _close(fig: Figure, src: Figure, ratio: float) -> bool:
    """Is ``src`` (in its own unit) the number ``fig`` was copied or rounded from?"""
    value, step = src.value / ratio, src.step / ratio
    gap, tiny = abs(value - fig.value), 1e-6 * max(1.0, fig.value)
    if step < fig.step * 0.999:                         # rounded or cut from a finer figure
        return gap < fig.step - tiny
    if step <= fig.step * 1.001:                        # printed with the same precision
        return gap <= (fig.step * 1.001 if fig.decimals and fig.digits > 3 else tiny)
    return gap <= tiny and src.digits >= 3              # "7,910" printed as "7,910.0"


# ------------------------------------------------------------------- the report

_TABLES = (("quarterly_financials", "Quarterly"), ("annual_summary", "Financial Summary"),
           ("valuation_multiples", "Valuation"), ("estimate_changes", "Estimates"))
_STATEMENTS = (("profit_loss", "Profit & Loss"), ("balance_sheet", "Balance Sheet"),
               ("cashflow", "Cashflow"), ("ratios", "Ratios"))
_TEXT_LISTS = (("summary_bullets", "Summary bullet"), ("key_highlights", "Key highlight"),
               ("investment_positives", "Key positive"), ("investment_risks", "Key risk"))
_COMPANY_TEXT = (("headline", "Headline"), ("description", "Description"),
                 ("rating_rationale", "Rating rationale"))
# field -> (name, how a document would word it); without the wording nearby, a
# matching number is a coincidence
_COMPANY_DATA = (("market_cap", "Market cap", r"market\s*cap"),
                 ("week52_high_low", "52-week high/low", r"52\s*-?\s*w"),
                 ("enterprise_value", "Enterprise value", r"enterprise\s*value\b"),
                 ("outstanding_shares", "Shares outstanding", r"shares?\s*(?:outstanding|in\s*issue)|outstanding\s*shares|no\.?\s*of\s*shares"),
                 ("free_float_pct", "Free float", r"free\s*float"),
                 ("dividend_yield_pct", "Dividend yield", r"dividend\s*yield"),
                 ("avg_volume", "Average volume", r"(?:average|avg|trading)[\w\s.]*volume"),
                 ("beta", "Beta", r"\bbeta\b"),
                 ("face_value", "Face value", r"face\s*value|par\s*value"))
_PRICES = (("cmp", "CMP", r"\bcmp\b|(?:market|share|stock|closing)\s*price"),
           ("target_price", "Target price", r"target\s*price|price\s*target|\btp\b"))
_LISTING_CODES = (("nse_code", "NSE code"), ("bse_code", "BSE code"), ("bloomberg_code", "Bloomberg code"))
_DERIVED_COLUMN_RE = re.compile(r"yoy|qoq|growth|chg|change", re.I)
_DERIVED_ROW_RE = re.compile(r"growth|(?<!interest )margin", re.I)
_TOTAL_RE = re.compile(r"\b(?:total|consolidated|overall|group)\b", re.I)


def _is_missing(cell) -> bool:
    return cell is None or (isinstance(cell, str) and cell.strip().lower() in
                            ("", "-", "–", "—", "nil", "null", "none", "na", "n/a", "nan"))


def _rows(block) -> List[dict]:
    rows = block.get("rows") if isinstance(block, dict) else None
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def _cell_figures(cell) -> List[Figure]:
    if isinstance(cell, bool):
        return []
    text = f"{cell:.10g}" if isinstance(cell, (int, float)) else str(cell)
    m = _FIGURE_RE.fullmatch(text.strip())          # "2017" in a cell is a value, not a year
    return [_figure(m)] if m else figures_in(text)


class Grounder:
    """Checks one report dict against a :class:`Source`. ``checks`` is the
    validator's record; what it has recomputed counts as derived."""

    def __init__(self, source: Source, data: dict, checks):
        self.source, self.data, self.checks = source, data, checks
        company = data.get("company") or {}
        m = re.search(rf"\b{_SCALE}\b", str(company.get("currency_unit") or ""), re.I)
        currency = re.search(_CURRENCY, str(company.get("currency_unit") or ""), re.I)
        self.unit = (_currency(currency.group()) if currency else "", _scale(m.group())) if m else None
        self.unit_votes = collections.Counter()
        self.checked = self.removed = 0

    # ---- entry points, in the order validator.py calls them

    def check_values(self) -> None:
        """Amounts and ratios the document must print. Runs before the arithmetic
        checks, so growth and margins are never recomputed from invented figures."""
        self._drop_unstated_basis()
        for block, name in self._blocks():
            self._check_table(block, name, derived=False)
        self._fix_unit_label()
        self._check_peers()
        shareholding = self.data.get("shareholding") or {}
        self._check_table({"columns": shareholding.get("period_labels"),
                           "rows": shareholding.get("rows")}, "Shareholding (%)", derived=False)
        charts = self.data.get("charts") or {}
        labels = charts.get("quarter_labels") or []
        for key, name in (("revenue", "Revenue"), ("ebitda", "EBITDA"), ("pat", "PAT")):
            name = self._name_series(charts, key, name)
            self._check_series(charts, key, f"{name} chart", labels, name)
        self._check_series(charts, "segment_values", "Mix chart", charts.get("segment_labels") or [], "")
        charts.pop("segment_total", None)           # only the document can say what the whole is
        total = self._segment_total(charts)
        if total is not None:
            charts["segment_total"] = total

    def check_derived(self) -> None:
        """Growth, margins and prose: these may also rest on a recomputed figure."""
        for block, name in self._blocks():
            self._check_table(block, name, derived=True)
        charts = self.data.get("charts") or {}
        labels = charts.get("quarter_labels") or []
        topline = charts.get("revenue_label") or "Revenue"
        for key, name in (("revenue_growth_pct", f"{topline} growth (%)"), ("ebitda_margin_pct", "EBITDA margin (%)"),
                          ("pat_margin_pct", "PAT margin (%)")):
            self._check_series(charts, key, f"{name[:-4]} chart", labels, name, needs_label=True)
        self._check_prose()

    # ---- tables

    def _blocks(self):
        for key, name in _TABLES:
            yield self.data.get(key), name
        statements = self.data.get("financial_statements") or {}
        for key, name in _STATEMENTS:
            yield statements.get(key), name

    def _check_table(self, block, name: str, derived: bool) -> None:
        columns = [str(c) for c in (block or {}).get("columns") or []] if isinstance(block, dict) else []
        for row in _rows(block):
            values = row.get("values")
            if not isinstance(values, list):
                continue
            label = str(row.get("label") or row.get("category") or "")
            evidence = {}
            for i, cell in enumerate(values):
                column = columns[i] if i < len(columns) else ""
                is_derived = bool(_DERIVED_COLUMN_RE.search(column) or _DERIVED_ROW_RE.search(label))
                if is_derived != derived or _is_missing(cell):
                    continue
                where = f"{name}: {label}, {column}".rstrip(", ")
                if (id(row), i) in self.checks.verified:
                    self.checked += 1
                    continue
                found = self._judge_cell(cell, f"{name} {label} {column}", label, where, column, derived)
                if found is None:
                    values[i] = None
                    self.checks.gaps.add(id(row))
                    self.checks.withdraw((id(row), i))
                else:
                    evidence[i] = found
            if not derived:
                self._one_item_per_row(values, evidence, columns, name, label)
                self._note_units(evidence)

    def _judge_cell(self, cell, context: str, label: str, where: str, period: str = "",
                    needs_label: bool = False):
        """Source figures behind a cell, or None after reporting it as unsupported.

        ``needs_label`` is for growth and margins: a small percentage nobody could
        recompute only counts when the document prints it beside the same item.
        """
        evidence = []
        for fig in _cell_figures(cell):
            self.checked += 1
            found, problem = self._assess(fig, context, label, period, needs_label)
            if problem:
                self._report(where, cell, problem[1], problem[0])
                return None
            if not found:
                self.checks.add(f"{where} (sum of its parts)", fig.value, fig.value, "ok")
            evidence += found
        return evidence

    def prints(self, value, label: str, period: str) -> bool:
        """Does the document itself give ``value`` for this line item and period?"""
        assessed = [self._assess(fig, label, label, period, True) for fig in _cell_figures(value)]
        return bool(assessed) and all(found and not problem for found, problem in assessed)

    def _assess(self, fig: Figure, context: str, label: str, period: str, needs_label: bool):
        """``(evidence, None)`` or ``([], (status, what the document says))``. No
        evidence and no problem means the figure is a sum of the document's rows."""
        name = read_label(label)
        items = name.items
        fig, loose, implied = self._typed(fig, context, items)
        found = self.source.find(fig, loose=loose, implied=implied)
        fitting = [s for s in found if self._fits(s, fig, name, needs_label)]
        named = [s for s in found if s.items]
        if items and named and not fig.is_common and not any(_same_item(items, s.items) for s in named):
            fitting = []                                # every label it has says otherwise

        if not fitting and self._is_sum(label, fig):
            return [], None
        if self._may_be_adjusted(fitting, label):
            return [], (WRONG_ITEM, "may be the adjusted figure")
        column = self._wrong_column(fig, fitting, items, period)
        if column:
            return [], (WRONG_PERIOD, f"source column: {column}")
        elsewhere = bool(fitting or named and fig.digits > 3)       # the number exists, under another name
        row = [s for s in self.source.row_cells.get(name.key, ()) if _clash(period, s.period, items) is False
               and (loose or s.figure.kind in ("", fig.kind))]
        if row and not any(s in found for s in row) and not any(s.items or s.row for s in fitting):
            return [], (WRONG_ITEM if elsewhere else NOT_IN_SOURCE, f"source: {row[0].figure.text}")
        if fitting:
            return [(fig, s) for s in fitting if not _clash(period, s.period, items)], None
        if elsewhere:
            return [], (WRONG_ITEM, f"source row: {_short(named[0].label, 40)}")
        return [], (NOT_IN_SOURCE, self._hint(fig))

    def _fits(self, src: _SourceFigure, fig: Figure, name: Label, needs_label: bool) -> bool:
        """Does the document give this number for the line item we print it under?"""
        if name.items and src.items:
            return _same_item(name.items, src.items)
        if name.key and src.row and (name.key <= src.row or src.row <= name.key):
            return True
        if not name.items:              # a label only this document can explain
            return not self.source.has_row(name.key) or not src.label or name.key <= read_label(src.label).key
        if src.row and self.source.has_row(name.key, src.page):
            return False                # the page has our row, and this is another one
        page = self.source.page_labels[src.page]
        return not needs_label and (not fig.is_common or _same_item(name.items, page.items)
                                    or name.words <= page.words)

    def _wrong_column(self, fig: Figure, fitting: List[_SourceFigure], items: FrozenSet[str],
                      period: str) -> Optional[str]:
        """The period this figure belongs to, when the document says it is not ours."""
        clash = {s: _clash(period, s.period, items) for s in fitting}
        if False in clash.values():
            return None
        for src in fitting:             # its row, or chart, gives our period another value
            if any(_clash(period, s.period, items) is False for s in self.source.lines[src.line]):
                return src.period or "another period"
        elsewhere = [s for s in fitting if clash[s]]
        if elsewhere and (len(elsewhere) == len(fitting)
                          or not fig.is_common and any(s.row for s in elsewhere)):
            return elsewhere[0].period
        return None

    def _may_be_adjusted(self, found: List[_SourceFigure], label: str) -> bool:
        """Is this figure "Adjusted net worth" rather than the "Net worth" we call it?

        A chart point may carry both, told apart only by the colour of the bars, and
        the text has no colours. Such a point vouches for neither, and nor does a
        table row that is itself labelled "Adjusted ...".
        """
        label = re.sub(r"\s*\([^()]*\)", "", label).strip()
        if not label or re.search(r"\badj", label, re.I):
            return False
        adjusted = rf"\badj(?:usted|\.)?\s+{re.escape(label)}\b"
        pages = self.source.pages_with(adjusted)
        unclear = [s for s in found if not s.label and s.period and s.page in pages
                   and sum(s.period == other.period for other in self.source.lines[s.line]) > 1]
        return bool(unclear) and all(s in unclear or re.search(adjusted, s.label, re.I) for s in found)

    def _typed(self, fig: Figure, context: str, items: FrozenSet[str]):
        """Give a bare cell the kind of number its row and column say it is."""
        if fig.kind or fig.scale:
            return fig, False, None
        if "%" in context or _DERIVED_COLUMN_RE.search(context) or items & _RATIOS:
            return fig._replace(kind="%"), False, None
        if "(x)" in context.lower() or items & _MULTIPLES:
            return fig._replace(kind="x"), False, None
        if items & _PER_SHARE or re.search(r"per share|\(rs\.?\)|\(₹\)", context, re.I):
            return fig, False, None
        if self.unit:
            fig = fig._replace(currency=fig.currency or self.unit[0])
        return fig, not items, self.unit

    def _is_sum(self, label: str, fig: Figure) -> bool:
        """"Borrowings & Debt Securities" = the document's two rows added up."""
        parts = [p for p in re.split(r"\s*(?:&|\+|,|\band\b)\s*", label.lower()) if len(p) > 2]
        if len(parts) < 2:
            return False
        for page in {page for page, _, _ in self.source.rows}:
            rows = {text.lower().strip(" -"): figs for p, text, figs in self.source.rows if p == page}
            if all(part in rows for part in parts):
                for column in zip(*(rows[part] for part in parts)):
                    total = Figure(0, 0, "", sum(f.value for f in column), max(f.decimals for f in column),
                                   9, "", None, "")
                    if _close(fig._replace(digits=9), total, 1.0):
                        return True
        return False

    def _one_item_per_row(self, values, evidence, columns, name, label) -> None:
        """Blank the years a row borrows from a different line item.

        "Revenue" may be income from operations or total income, but a row that
        starts as one and ends as the other shows growth that never happened.
        """
        kinds = {i: {item for _, s in found for item in s.items} & (_REVENUE - {"revenue"})
                 for i, found in evidence.items()}
        kinds = {i: k for i, k in kinds.items() if k}
        if not kinds or set.intersection(*kinds.values()):
            return
        keep = max(sorted({item for k in kinds.values() for item in k}),
                   key=lambda item: (sum(item in k for k in kinds.values()),
                                     max(i for i, k in kinds.items() if item in k)))
        for i, k in kinds.items():
            if keep not in k:
                column = columns[i] if i < len(columns) else ""
                self._report(f"{name}: {label}, {column}", values[i], f"source row: {sorted(k)[0]}", WRONG_ITEM)
                values[i] = None

    def _note_units(self, evidence) -> None:
        """Record, per cell, which unit makes it agree with the page it came from."""
        for found in evidence.values():
            votes = set()
            for fig, src in found:
                if not self.unit or fig.kind or src.figure.scale:
                    continue
                scales = {scale for cur, scale in self.source.page_units[src.page] if cur in ("", self.unit[0])}
                if len(scales) == 1:
                    copied_as_is = _close(fig, src.figure, 1.0)
                    votes.add(scales.pop() if copied_as_is else self.unit[1])
            if votes:
                self.unit_votes[self.unit[1] if self.unit[1] in votes else min(votes)] += 1

    def _fix_unit_label(self) -> None:
        """Correct a unit label the tables themselves contradict: figures copied
        from "₹ million" pages under a "Rs. cr" heading are all ten times off."""
        if not self.unit or not self.unit_votes:
            return
        scale, votes = self.unit_votes.most_common(1)[0]
        if scale == self.unit[1] or votes < 5 or votes < 4 * self.unit_votes[self.unit[1]]:
            return
        company, name = self.data["company"], {1e5: "lakh", 1e6: "mn", 1e7: "cr", 1e9: "bn"}.get(scale)
        if name:
            old = company["currency_unit"]
            company["currency_unit"] = re.sub(rf"\b{_SCALE}\b", name, old, flags=re.I)
            self.unit = (self.unit[0], scale)
            self.checks.add("Unit of the tables", old, company["currency_unit"], "corrected")

    def _check_peers(self) -> None:
        block = self.data.get("peer_comparison") or {}
        columns = [str(c) for c in block.get("columns") or []]
        for row in _rows(block):
            values = row.get("values")
            for i, cell in enumerate(values if isinstance(values, list) else []):
                column = columns[i] if i < len(columns) else ""
                if i and not _is_missing(cell) and self._judge_cell(
                        cell, column, column, f"Peers: {values[0]}, {column}") is None:
                    values[i] = None

    # ---- charts

    def _check_series(self, charts: dict, key: str, name: str, labels: list, label: str,
                      needs_label: bool = False) -> None:
        series = charts.get(key)
        for i, value in enumerate(series if isinstance(series, list) else []):
            if _is_missing(value) or isinstance(value, bool) or not isinstance(value, (int, float)):
                continue
            at = labels[i] if i < len(labels) else f"#{i + 1}"
            if ("charts", key, i) in self.checks.verified or self._is_series_growth(charts, key, i):
                self.checked += 1
            elif self._judge_cell(value, label, label, f"{name}, {at}", str(at), needs_label) is None:
                series[i] = None

    def _name_series(self, charts: dict, key: str, label: str) -> str:
        """What a chart's bars really are, by the document's own row labels.

        Banks have no revenue or EBITDA line, so a model fills those series with net
        interest income and operating profit. The figures are right and the title is
        not: name the chart after the row (``<key>_label``, used by charts.py).
        """
        named = []
        for value in charts.get(key) if isinstance(charts.get(key), list) else []:
            figures = [] if _is_missing(value) else _cell_figures(value)
            for fig in figures:
                fig, loose, implied = self._typed(fig, label, line_items(label))
                items = [s.items for s in self.source.find(fig, loose=loose, implied=implied) if s.items]
                if items and not fig.is_common:
                    named.append(frozenset().union(*items))
        shared = frozenset.intersection(*named) if named else frozenset()
        if not shared & ({"net interest income", "operating profit"}) or line_items(label) & shared:
            return label
        charts[f"{key}_label"] = min(shared & {"net interest income", "operating profit"}).capitalize()
        return charts[f"{key}_label"]

    def _segment_total(self, charts: dict) -> Optional[float]:
        """What the parts of the mix chart add up to, if the document prints that sum.

        A model may list 8 of a company's 12 entities, and shares of those 8 are
        shares of nothing. The sum has to be on the page the parts came from, in
        the same column where that is known. A row that calls itself the total may
        be 1% off, for what a group eliminates between its own companies; any other
        figure has to match, and be long enough not to match by chance.
        """
        labels, series = charts.get("segment_labels"), charts.get("segment_values")
        parts = [(str(label), value) for label, value in
                 zip(labels if isinstance(labels, list) else [], series if isinstance(series, list) else [])
                 if isinstance(value, (int, float)) and not isinstance(value, bool)]
        if len(parts) < 2 or any(value <= 0 for _, value in parts):
            return None
        cells = []
        for label, value in parts:
            key = read_label(label).key
            cells.append([s for fig in _cell_figures(value) for s in self.source.find(fig, loose=True)
                          if not s.row or not key or key & s.row])
        total = sum(value for _, value in parts)
        for page in set.intersection(*({s.page for s in found} for found in cells)):
            here = [[s for s in found if s.page == page] for found in cells]
            periods = set.intersection(*({s.period for s in found} for found in here))
            rounding = sum(min(s.figure.step for s in found) for found in here) / 2
            for src in self.source.figures:
                named = _TOTAL_RE.search(src.label)
                if (src.page != page or src.figure.kind == "%" or periods and src.period not in periods
                        or src.figure.is_common and not named):
                    continue
                slack = 0.01 * total if named else rounding
                if abs(src.figure.value - total) <= slack + 1e-9:
                    return src.figure.value
        return None

    def _is_series_growth(self, charts: dict, key: str, i: int) -> bool:
        """A growth point that follows from the chart's own bars."""
        bars = charts.get("revenue")
        if key != "revenue_growth_pct" or not isinstance(bars, list) or i >= len(bars):
            return False
        now = bars[i]
        priors = [b for j, b in enumerate(bars) if j < i and isinstance(b, (int, float)) and b]
        return isinstance(now, (int, float)) and any(
            abs((now / b - 1) * 100 - charts[key][i]) <= 0.15 for b in priors)

    # ---- prose

    def _check_prose(self) -> None:
        for key, name in _TEXT_LISTS:
            items = self.data.get(key) or []
            for n, text in enumerate(items):
                if isinstance(text, str):
                    items[n] = self._clean_text(text, f"{name} {n + 1}")
        if isinstance(self.data.get("outlook_valuation"), str):
            self.data["outlook_valuation"] = self._clean_text(self.data["outlook_valuation"], "Outlook")
        company = self.data.get("company") or {}
        for key, name in _COMPANY_TEXT:
            if isinstance(company.get(key), str):
                company[key] = self._clean_text(company[key], name)

    def _clean_text(self, text: str, name: str) -> str:
        """``text`` with every figure the source does not support taken out."""
        found = figures_in(text)
        supported = [self._supports(text, fig) for fig in found]
        unsupported = []
        for k, fig in enumerate(found):
            self.checked += 1
            others = [f for f, ok in zip(found, supported) if ok and f is not fig]
            if not supported[k] and not _follows_from(fig, others):
                unsupported.append(fig)
                self._report(f"{name}: {_short(text, 46)}", fig.text, self._hint(fig))
        for fig in reversed(unsupported):
            text = _remove(text, fig)
        return text

    def _supports(self, text: str, fig: Figure) -> bool:
        if not (fig.kind or fig.scale or fig.currency or fig.decimals) and fig.value <= 12:
            return True         # "top 3 clients", "a 10-year track record"
        if fig.kind == "%" and any(abs(fig.value - abs(d)) <= 0.55 * fig.step + 1e-9
                                   for d in self.checks.derived):
            return True
        return bool(self.source.find(fig, approx=bool(_APPROX_RE.search(text[:fig.start]))))

    # ---- company data and labels

    def check_company_data(self) -> None:
        """Quote-page fields the model filled in. Runs before Yahoo Finance fills
        the blanks, so live data replaces anything recalled from memory."""
        for fields, wanted in ((self.data.get("company_data"), _COMPANY_DATA),
                               (self.data.get("company"), _PRICES)):
            for key, name, wording in wanted:
                cell = fields.get(key) if isinstance(fields, dict) else None
                if _is_missing(cell):
                    continue
                pages = self.source.pages_with(wording)
                figures = _cell_figures(cell)
                self.checked += len(figures)
                if not all(any(s.page in pages for s in self.source.find(f, loose=not f.kind)) for f in figures):
                    self._report(name, cell, None)
                    fields[key] = None
        self._check_listing_codes()

    def _check_listing_codes(self) -> None:
        """Keep a code only if the document prints it: the model makes up Bloomberg codes. The NSE
        series goes, because Yahoo Finance knows "JSWENERGY" but not "JSWENERGY-EQ"."""
        company = self.data.get("company")
        for key, name in _LISTING_CODES if isinstance(company, dict) else ():
            if _is_missing(company.get(key)):
                continue
            code = re.sub(r"\s*-\s*EQ$", "", str(company[key]).strip().upper())
            printed = r"\s+".join(re.escape(part) for part in code.split())
            if self.source.pages_with(rf"(?-i:(?<!\w){printed}(?!\w))"):
                company[key] = code
            else:
                self.checks.add(name, str(company[key]), None, NOT_IN_SOURCE)       # not a figure: not counted
                company[key] = None

    def _drop_unstated_basis(self) -> None:
        """Strip "Consolidated" or "Standalone" from titles when the document never says it."""
        statements = self.data.get("financial_statements") or {}
        blocks = [self.data.get("quarterly_financials")] + [statements.get(k) for k, _ in _STATEMENTS]
        for word in ("consolidated", "standalone"):
            if self.source.pages_with(rf"\b{word}"):
                continue
            for block in blocks:
                if isinstance(block, dict) and isinstance(block.get("title"), str):
                    title = re.sub(rf"\s*[(\-–,]*\s*\b{word}\b\)?", "", block["title"], flags=re.I).strip(" -–,")
                    if title != block["title"]:
                        self.checks.add(f"Title: {block['title']}", word.title(), "basis not stated", NOT_IN_SOURCE)
                        block["title"] = title

    # ---- reporting

    def _hint(self, fig: Figure) -> Optional[str]:
        """What the document says instead, when the same digits carry another unit or currency."""
        for src in self.source._near(fig.value - 1e-9, fig.value + 1e-9):
            s = src.figure
            if s.scale and fig.scale and s.digits == fig.digits and (
                    s.scale != fig.scale or (s.currency and s.currency != fig.currency)):
                return f"source: {s.text}"
        return None

    def _report(self, where: str, reported, computed, status: str = NOT_IN_SOURCE) -> None:
        self.removed += 1
        self.checks.add(where, str(reported), computed, status)


# ------------------------------------------------------------------------ prose

def _short(text: str, limit: int) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + "…"


def _follows_from(fig: Figure, others: List[Figure]) -> bool:
    """Is ``fig`` the growth or the change between two supported figures beside it?"""
    if fig.kind == "%":
        amounts = [f for f in others if f.kind == "" and f.value]
        return any(abs(abs(a.value / b.value - 1) * 100 - fig.value) <= 0.6 * fig.step
                   for a in amounts for b in amounts if a is not b and a.scale == b.scale)
    if fig.kind == "bps":
        rates = [f for f in others if f.kind == "%"]
        return any(abs(abs(a.value - b.value) * 100 - fig.value) <= 1e-6 for a in rates for b in rates)
    return False


_PREPOSITION_RE = re.compile(r"\s+(?:(?:up|down)\s+)?(?:of|to|at|by|from|around|about|near(?:ly)?|over|above|~)\s*$", re.I)
_QUALIFIER_RE = re.compile(r"^\s*(?:y-?o-?y|q-?o-?q|year-on-year|quarter-on-quarter|sequentially|annually)\b", re.I)
_CLAUSE_END_RE = re.compile(r"^\s*(?:$|[.,;:)]|(?:during|in|for|as|on|with|while|which|driven|supported|led|aided|"
                            r"reflecting|amid|despite|due|after|before|this|last|across)\b)", re.I)


def _remove(text: str, fig: Figure) -> str:
    """Take a figure out of a sentence, with its preposition where that reads well:
    "reached a high of Rs. 1,705 Mn during Q2" becomes "reached a high during Q2"."""
    before, after = text[:fig.start], text[fig.end:]
    if text[fig.start:fig.end].count("(") > text[fig.start:fig.end].count(")"):
        before += "("
    open_at = before.rfind("(")
    if open_at > before.rfind(")") and ")" in after:            # "(+5.2% YoY)"
        close_at = after.index(")")
        rest = before[open_at + 1:] + after[:close_at]
        if not figures_in(rest) and len(rest.split()) <= 2:
            return re.sub(r" {2,}", " ", before[:open_at].rstrip() + after[close_at + 1:])
    qualifier = _QUALIFIER_RE.match(after)
    tail = after[qualifier.end():] if qualifier else after
    lead = _PREPOSITION_RE.search(before)
    if lead and _CLAUSE_END_RE.match(tail):
        return before[:lead.start()] + tail
    gap = "" if not before or before[-1] in " (" else " "
    return f"{before}{gap}{REMOVED}{'' if not after or after[0] in ' .,;:)' else ' '}{after}"
