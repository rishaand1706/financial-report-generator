"""
page_layout.py — Turn a page's character grid into compact text the model can read.

A "grid" is the page drawn in a fixed-width font: every word sits at the column
where it sat on the slide. pypdf's layout mode produces one on the server, and
static/index.html produces the same thing in the browser for large PDFs.

Sending the grid as it is would cost 2-3x the characters, so ``compact_page``
squeezes the gaps. That is safe for tables and KPI tiles, where a value stays on
its label's line or under it. It is not safe for bar and line charts: each data
label floats at its bar's height, so once the gaps go, nothing says which year a
value belongs to. Those values are attached to their axis labels first:

        54,236                                 FY22: 20,305   FY23: 30,129   FY24: 54,236
    30,129                     becomes
    20,305
    FY22   FY23   FY24
"""
import re
from typing import Iterable, List, NamedTuple

COLUMN_GAP = "   "          # what separates two columns in the compact text
_MIN_COLUMN_GAP = 4         # justified prose leaves 2-3 spaces between words
_MIN_AXIS_LABELS = 3
_MAX_OFFSET = 0.3           # how far off-centre a value may sit, in label spacings
_MIN_COVERAGE = 0.6         # share of the axis labels that must receive a value
_NEW_CHART_GAP = 3.0        # a gap this many spacings wide separates two charts

_MONTH = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*"
_YEAR = r"['’]?\d{2}(?:\d{2})?"
PERIOD = (rf"(?:(?:Q[1-4]|[1-4]Q|H[12]|[12]H|9M|6M|3M)[ -]?(?:FY ?)?{_YEAR}[AE]?"
          rf"|FY ?{_YEAR}[AE]?"
          rf"|{_MONTH}[ .-]?(?:\d{{1,2}}, ?)?{_YEAR}"
          r"|(?:19|20)\d{2})")
# "Q2-" or "Sep 30," with its year on the line below
_HALF_PERIOD_RE = re.compile(rf"(?<!\S)(?:(?:Q[1-4]|H[12]|9M)-|{_MONTH} \d{{1,2}},)(?!\S)")
_LONE_YEAR_RE = re.compile(r"(?<!\S)((?:19|20)\d{2})[1-9]?(?!\S)")        # "20261": 2026, note 1
_NOTE_RE = re.compile(r"\s*\(?([1-9])\)?[.):]?\s+[A-Z(]")                 # "2. Excludes interest on ..."
_DECIMAL_RE = re.compile(r"(?<![\w.,])\d[\d,]*\.(\d+)(?![\w.,]|\)?\s?%)")
# "Gross NPA   (3)   0.7%": the note mark is part of the label, not the first value
_LOOSE_MARK_RE = re.compile(rf"(?<=[A-Za-z)]){COLUMN_GAP}(\(\d\))(?={COLUMN_GAP}[(\-]?[\d,]+(?:\.\d|%))")
_SUPERSCRIPT = dict(zip("123456789", "¹²³⁴⁵⁶⁷⁸⁹"))
_VALUE = r"[(+\-−]?(?:₹ ?|Rs\.? ?)?\d[\d,]*(?:\.\d+)?(?: ?%|x)?\)?"

_CELL_RE = re.compile(r"\S+(?: \S+)*")                    # words split by single spaces
_FOOTNOTE_RE = re.compile(r"\(\d\)")                      # "(1) 2,283"
_ONLY_FOOTNOTES_RE = re.compile(r"(?:\s*\(\d\))+\s*")
_PERIODS_RE = re.compile(rf"{PERIOD}(?: {PERIOD})*")
_VALUES_RE = re.compile(rf"{_VALUE}(?: {_VALUE})*")


class _Token(NamedTuple):
    start: int
    end: int
    text: str
    kind: str       # "period", "value" or "text"

    @property
    def centre(self) -> float:
        return (self.start + self.end) / 2


def _tokens(line: str) -> List[_Token]:
    """Split a grid line into axis labels, numeric values and text cells."""
    line = _FOOTNOTE_RE.sub(lambda m: " " * len(m.group()), line)
    out = []
    for cell in _CELL_RE.finditer(line):
        for kind, whole, part in (("period", _PERIODS_RE, PERIOD), ("value", _VALUES_RE, _VALUE)):
            if whole.fullmatch(cell.group()):
                out += [_Token(cell.start() + m.start(), cell.start() + m.end(), m.group(), kind)
                        for m in re.finditer(part, cell.group())]
                break
        else:
            out.append(_Token(cell.start(), cell.end(), cell.group(), "text"))
    return out


def _axes(tokens: List[_Token]) -> List[List[_Token]]:
    """The chart axes on one line: runs of period labels, one run per chart.

    A run with text just left of it ("Particulars  Q2FY27  Q1FY27") is a table
    header: its values are below it and already in order.
    """
    runs, run, before = [], [], None
    for tok in tokens + [None]:
        if tok is not None and tok.kind == "period":
            run.append(tok)
            continue
        if run and (before is None or before.kind != "text"):
            runs.append(run)
        run, before = [], tok

    axes = []
    for run in runs:
        gap = _NEW_CHART_GAP * _spacing(run) if len(run) > 1 else 0
        chart = [run[0]]
        for prev, tok in zip(run, run[1:]):
            if tok.centre - prev.centre >= gap:         # charts side by side
                axes.append(chart)
                chart = []
            chart.append(tok)
        axes.append(chart)
    return [axis for axis in axes if len(axis) >= _MIN_AXIS_LABELS]


def _spacing(axis: List[_Token]) -> float:
    gaps = sorted(b.centre - a.centre for a, b in zip(axis, axis[1:]))
    return gaps[len(gaps) // 2]


def _match(axis: List[_Token], tokens: List[_Token]):
    """``(token, label index)`` for each value centred on one of the axis labels."""
    spacing = _spacing(axis)
    pairs = []
    for tok in tokens:
        i = min(range(len(axis)), key=lambda k: abs(axis[k].centre - tok.centre))
        if tok.kind == "value" and abs(axis[i].centre - tok.centre) <= _MAX_OFFSET * spacing:
            pairs.append((tok, i))
    return pairs


def _inside(axis: List[_Token], tokens: List[_Token]) -> List[_Token]:
    half = _spacing(axis) / 2
    return [t for t in tokens if t.end > axis[0].centre - half and t.start < axis[-1].centre + half]


def _is_table_row(axis: List[_Token], tokens: List[_Token], leading: bool = True) -> bool:
    """True for "Total income   5,670   5,398": a text label, then evenly spaced
    values that run under or over the axis labels. With ``leading``, the label
    must open the line, so a note beside a chart does not count as one."""
    inside = [t for t in _inside(axis, tokens) if t.kind == "value"]
    if not inside:
        return False
    first = tokens.index(inside[0])
    while first and tokens[first - 1].kind == "value" and (
            tokens[first].centre - tokens[first - 1].centre <= 2.5 * _spacing(axis)):
        first -= 1
    if not first or tokens[first - 1].kind != "text" or tokens[first - 1].text.startswith("•"):
        return False
    if leading and first > 1:
        return False
    row = [t for t in tokens[first:] if t.kind == "value"]
    return len(row) >= 3 or len({i for _, i in _match(axis, inside)}) >= max(2, len(axis) // 2)


def _is_table_header(axis: List[_Token], below: Iterable[List[_Token]]) -> bool:
    """True when the first thing under the labels is a table row lined up with them."""
    for tokens in below:
        if _inside(axis, tokens):
            return (_is_table_row(axis, tokens, leading=False)
                    and len({i for _, i in _match(axis, tokens)}) >= max(2, len(axis) // 2))
    return False


def _values_above(axis: List[_Token], above: Iterable[List[_Token]]):
    """Match the values over an axis to its labels by horizontal position.

    ``above`` holds the lines over the axis, nearest first. Returns
    ``(line offset, token, label index)`` for each match, and stops at whatever
    ends the chart: its title or legend, another axis, or a table row.
    """
    found = []
    for offset, tokens in enumerate(above):
        inside = _inside(axis, tokens)
        if any(t.kind != "value" for t in inside) or _is_table_row(axis, tokens):
            break
        found += [(offset, tok, i) for tok, i in _match(axis, inside)]
    return found


def _blank(line: str, start: int, end: int) -> str:
    return line[:start] + " " * (end - start) + line[end:]


def attach_chart_values(lines: List[str]) -> List[str]:
    """Rewrite each chart's floating values as ``label: value`` on its axis line."""
    lines = list(lines)
    tokens = [_tokens(ln) for ln in lines]
    charts = [[] for _ in lines]
    for row in range(1, len(lines)):
        for axis in _axes(tokens[row]):
            if _is_table_header(axis, (tokens[i] for i in range(row + 1, len(tokens)))):
                continue
            found = _values_above(axis, (tokens[i] for i in range(row - 1, -1, -1)))
            if len({i for _, _, i in found}) < max(2, _MIN_COVERAGE * len(axis)):
                continue
            values = [[] for _ in axis]
            for offset, tok, i in sorted(found, key=lambda f: (-f[0], f[1].start)):
                values[i].append(tok.text)          # top of the chart first, then left to right
                src = row - 1 - offset
                lines[src] = _blank(lines[src], tok.start, tok.end)
            lines[row] = _blank(lines[row], axis[0].start, axis[-1].end)
            charts[row].append((" " * _MIN_COLUMN_GAP).join(
                f"{label.text}: {', '.join(vals) or '-'}" for label, vals in zip(axis, values)))
    return [ln for chart, line in zip(charts, lines) for ln in chart + [line]]


def join_split_periods(lines: List[str]) -> List[str]:
    """Bring a year printed under its quarter or date back up to it.

        (Rs. bn)   Q2-    H1-    Q1-                 (Rs. bn)   Q2-2025   H1-2025   Q1-2026
                   2025   2025   2026     becomes
    """
    lines = list(lines)
    for row in range(len(lines) - 1):
        tops = list(_HALF_PERIOD_RE.finditer(lines[row]))
        years = [[y for y in _LONE_YEAR_RE.finditer(lines[row + 1]) if y.start() < t.end() and t.start() < y.end()]
                 for t in tops]
        if len(tops) < 2 or any(len(below) != 1 for below in years):
            continue
        for top, (year,) in reversed(list(zip(tops, years))):
            space = " " if top.group()[-1] == "," else ""
            text = f"{top.group()}{space}{year.group(1)}\t"            # the tab marks the column's end
            rest = lines[row][top.end():]
            spare = min(len(rest) - len(rest.lstrip(" ")), len(text) - len(top.group()))
            lines[row] = lines[row][:top.start()] + text + rest[spare:]     # later columns stay put
            lines[row + 1] = _blank(lines[row + 1], year.start(), year.end())
    return lines


def detach_note_marks(lines: List[str]) -> List[str]:
    """Turn a footnote mark that ran into a number back into a superscript.

    "4.32   4.272   4.31   4.302" on a page with a note 2 is 4.32, 4.27², 4.31 and
    4.30²: the row has two decimals, and every third one is the note's number.
    """
    notes = {m.group(1) for m in map(_NOTE_RE.match, lines) if m}
    lines = list(lines)
    for row, line in enumerate(lines) if notes else ():
        numbers = list(_DECIMAL_RE.finditer(line))
        places = min((len(m.group(1)) for m in numbers), default=0)
        longer = [m for m in numbers if len(m.group(1)) > places]
        if (len(numbers) - len(longer) >= 2 and all(len(m.group(1)) == places + 1 for m in longer)
                and len({m.group()[-1] for m in longer}) == 1 and longer[0].group()[-1] in notes):
            for m in longer:
                line = line[:m.end() - 1] + _SUPERSCRIPT[m.group()[-1]] + line[m.end():]
            lines[row] = line
    return lines


def compact_page(grid: str) -> str:
    """A page grid as compact text: chart values attached, gaps squeezed, no blank lines."""
    lines = join_split_periods([ln.expandtabs(4) for ln in grid.split("\n")])
    lines = detach_note_marks(attach_chart_values(lines))
    lines = [re.sub(r" *\t *| {2,}", lambda m: COLUMN_GAP if "\t" in m.group() or len(m.group()) >= _MIN_COLUMN_GAP
                    else " ", ln.strip()) for ln in lines]
    lines = [_LOOSE_MARK_RE.sub(r" \1", ln) for ln in lines]
    return "\n".join(ln for ln in lines if ln and not _ONLY_FOOTNOTES_RE.fullmatch(ln))
