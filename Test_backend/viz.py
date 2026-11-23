"""
Heuristic extraction of chartable data from an agent's markdown response.

The Fund Analyst agent answers in markdown, frequently including a GitHub-style
table (AUM trends, holdings weights, benchmark comparisons, etc.). This module
finds the first such table and turns it into a `VizSpec` dict that matches the
frontend Zod schema (lib/viz.ts), so the server can emit a `render_visualization`
tool call and the chat draws a bar graph + pie chart.

Returns None when there's nothing meaningful to chart.
"""

from __future__ import annotations

import re
from typing import Optional

# Cap how many rows we chart so a 200-row holdings dump stays readable.
_MAX_CATEGORIES = 30
# Require at least this fraction of a column's cells to be numeric to treat it
# as a numeric series.
_NUMERIC_RATIO = 0.6


def _to_number(cell: str) -> Optional[float]:
    """Parse a table cell into a float, tolerating ₹, commas, %, Cr, (neg)."""
    s = cell.strip()
    if not s or s in {"-", "--", "N/A", "n/a", "NA", "—"}:
        return None

    negative = s.startswith("(") and s.endswith(")")

    # Keep digits, sign and decimal point; drop currency/units/commas/percent.
    cleaned = re.sub(r"[,_\s]", "", s)
    cleaned = re.sub(r"[^0-9.\-]", "", cleaned)
    if cleaned in {"", "-", ".", "-.", "--"}:
        return None
    # Guard against strings like "1-2" collapsing weirdly.
    if cleaned.count("-") > 1 or cleaned.count(".") > 1:
        return None

    try:
        value = float(cleaned)
    except ValueError:
        return None
    return -value if negative else value


_TIME_RE = re.compile(
    r"\b(20\d\d|19\d\d|jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec|"
    r"q[1-4]|week|month|year|quarter|day|date)\b",
    re.IGNORECASE,
)
_PIE_RE = re.compile(
    r"weight|alloc|holding|share|exposure|composition|breakdown|percent|portion|split",
    re.IGNORECASE,
)


_UNIT_RE = re.compile(r"\s*[\(\[]\s*([^)\]]+?)\s*[\)\]]\s*$")


def _split_name_unit(name: str) -> tuple[str, Optional[str]]:
    """Split 'AUM (Cr)' -> ('AUM', 'Cr'); 'Weight (%)' -> ('Weight', '%')."""
    name = (name or "").strip()
    m = _UNIT_RE.search(name)
    if m:
        unit = m.group(1).strip()
        base = name[: m.start()].strip() or name
        return base, (unit or None)
    if name.endswith("%"):
        return (name[:-1].strip() or name), "%"
    return name, None


def _guess_chart_type(categories: list, series: list, title: str = "") -> str:
    """Pick a single chart type: 'line' for time series, 'pie' for shares,
    'bar' for comparisons across funds/categories."""
    cats_text = " ".join(str(c) for c in categories)
    # Dates / months / quarters: a trend. Lines once there are enough points
    # to show a shape; a handful of periods still reads better as bars.
    if _TIME_RE.search(cats_text):
        return "line" if len(categories) >= 4 else "bar"
    # A single "part-of-whole" metric (weights, allocation, %) reads well as a pie.
    if len(series) == 1:
        haystack = f"{title} {series[0].get('name', '')}"
        if _PIE_RE.search(haystack):
            return "pie"
    return "bar"


def _split_row(line: str) -> list[str]:
    line = line.strip()
    if line.startswith("|"):
        line = line[1:]
    if line.endswith("|"):
        line = line[:-1]
    return [c.strip() for c in line.split("|")]


_MD_INLINE_RE = re.compile(r"(\*\*|__|\*|_|`)(.+?)\1")


def _md_plain(text: str) -> str:
    """'**Fund Name**' -> 'Fund Name' (bold/italic/code markers, links)."""
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text or "")
    prev = None
    while prev != text:
        prev, text = text, _MD_INLINE_RE.sub(r"\2", text)
    return text.strip()


def _is_separator(line: str) -> bool:
    cells = _split_row(line)
    if not cells:
        return False
    return all(re.fullmatch(r":?-{2,}:?", c.strip()) is not None for c in cells if c != "")


def _find_table(lines: list[str]) -> Optional[tuple[list[str], list[list[str]]]]:
    """Return (header, rows) for the first valid markdown table, else None."""
    n = len(lines)
    for i in range(n - 1):
        header_line = lines[i]
        sep_line = lines[i + 1]
        if "|" not in header_line or "|" not in sep_line:
            continue
        if not _is_separator(sep_line):
            continue

        header = [_md_plain(c) for c in _split_row(header_line)]
        if len(header) < 2:
            continue

        rows: list[list[str]] = []
        j = i + 2
        while j < n and "|" in lines[j] and lines[j].strip():
            cells = [_md_plain(c) for c in _split_row(lines[j])]
            # Normalize cell count to the header width.
            if len(cells) < len(header):
                cells += [""] * (len(header) - len(cells))
            rows.append(cells[: len(header)])
            j += 1

        if len(rows) >= 2:
            return header, rows
    return None


def extract_viz_spec(text: str) -> Optional[dict]:
    """Build a VizSpec dict from the first chartable table in `text`, or None."""
    if not text or "|" not in text:
        return None

    found = _find_table(text.splitlines())
    if not found:
        return None
    header, rows = found

    rows = rows[:_MAX_CATEGORIES]
    categories = [r[0].strip() or f"#{idx + 1}" for idx, r in enumerate(rows)]

    series: list[dict] = []
    units: list[str] = []
    for col in range(1, len(header)):
        parsed = [_to_number(r[col]) for r in rows]
        numeric = [p for p in parsed if p is not None]
        if not parsed or len(numeric) / len(parsed) < _NUMERIC_RATIO:
            continue
        values = [float(p) if p is not None else 0.0 for p in parsed]
        raw_name = header[col].strip() or f"Series {col}"
        name, unit = _split_name_unit(raw_name)
        if unit:
            units.append(unit)
        series.append({"name": name, "values": values})

    if not series:
        return None

    title = header[0].strip() or "Visualization"
    spec: dict = {
        "title": title,
        "chartType": _guess_chart_type(categories, series, title),
        "categories": categories,
        "series": series,
    }
    # Use a shared unit as the value label (e.g. "Cr", "%"), if any.
    if units and all(u == units[0] for u in units):
        spec["valueLabel"] = units[0]
    return spec


# ---------------------------------------------------------------------------
# LLM fallback: many answers (e.g. Neo4j AUM trends) come back as prose, not a
# markdown table. When there's no table but the text clearly contains a numeric
# series, ask the shared LLM to structure it into a VizSpec.
# ---------------------------------------------------------------------------

_VIZ_PROMPT = (
    "You convert a mutual-fund assistant's answer into chart data.\n"
    "If the answer reports a numeric series across time periods or categories that is "
    "meaningful to visualize (AUM over months, returns over periods, holding weights, "
    "fund comparisons, etc.), respond with ONLY a JSON object of this exact shape:\n"
    '{"title": "...", "chartType": "bar", "categories": ["..."], '
    '"series": [{"name": "...", "values": [0]}], "valueLabel": "..."}\n'
    "Rules:\n"
    "- `chartType` must be exactly one of: \"line\" (a series over time: NAV history, "
    "rolling returns, quartile ranks by month/quarter), \"bar\" (comparisons across funds, "
    "categories or a few periods like 1Y/3Y/5Y) or \"pie\" (composition / share of a whole, "
    "e.g. holding weights). Pick ONE; never use both.\n"
    "- Several funds, or a fund vs its benchmark, over the same periods: one series per "
    "fund/index, all sharing the same `categories`.\n"
    "- `categories` and every `series.values` array MUST be the same length and have >= 2 entries.\n"
    "- `values` must be plain numbers (no currency symbols, commas, or % signs).\n"
    "- Order time-series points chronologically (oldest first).\n"
    "- If the answer is NOT chartable, respond with exactly: NONE\n"
)


def _coerce_llm_text(resp) -> str:
    content = getattr(resp, "content", resp)
    if isinstance(content, list):
        content = "".join(str(p) for p in content)
    return str(content).strip()


def _validate_spec(spec) -> Optional[dict]:
    """Sanitize an arbitrary dict into a valid VizSpec, or None."""
    if not isinstance(spec, dict):
        return None

    categories = spec.get("categories")
    series_in = spec.get("series")
    if not isinstance(categories, list) or len(categories) < 2:
        return None
    if not isinstance(series_in, list) or not series_in:
        return None

    categories = [str(c) for c in categories]

    clean_series: list[dict] = []
    derived_units: list[str] = []
    for s in series_in:
        if not isinstance(s, dict):
            continue
        values = s.get("values")
        if not isinstance(values, list) or len(values) != len(categories):
            continue
        try:
            nums = [float(v) for v in values]
        except (TypeError, ValueError):
            continue
        name, unit = _split_name_unit(str(s.get("name") or "Series"))
        if unit:
            derived_units.append(unit)
        clean_series.append({"name": name, "values": nums})

    if not clean_series:
        return None

    chart_type = spec.get("chartType")
    # We only ever show ONE chart, so coerce "both"/missing into a sensible pick.
    if chart_type not in {"bar", "pie", "line"}:
        chart_type = _guess_chart_type(categories, clean_series, str(spec.get("title") or ""))
    out: dict = {
        "title": str(spec.get("title") or "Visualization"),
        "chartType": chart_type,
        "categories": categories,
        "series": clean_series,
    }
    value_label = spec.get("valueLabel")
    if value_label:
        out["valueLabel"] = str(value_label)
    elif derived_units and all(u == derived_units[0] for u in derived_units):
        out["valueLabel"] = derived_units[0]
    return out


def llm_extract_viz_spec(text: str, llm) -> Optional[dict]:
    """Use the shared LLM to structure a prose answer into a VizSpec, or None."""
    if not text or llm is None:
        return None
    try:
        raw = _coerce_llm_text(llm.invoke(f"{_VIZ_PROMPT}\n\nAnswer:\n{text}"))
    except Exception:  # noqa: BLE001 - charting must never break the chat
        return None

    if not raw or raw.upper().startswith("NONE"):
        return None

    # Strip code fences and isolate the first JSON object.
    raw = re.sub(r"```(?:json)?", "", raw).replace("```", "").strip()
    match = re.search(r"\{.*\}", raw, re.DOTALL)
    if not match:
        return None
    try:
        import json

        spec = json.loads(match.group(0))
    except Exception:  # noqa: BLE001
        return None
    return _validate_spec(spec)


# ---------------------------------------------------------------------------
# Explicit ```chart``` block emitted by the agent (preferred path).
# The agent's system prompt instructs it to append a fenced `chart` block with
# a JSON VizSpec when the data is chartable. This is deterministic and accurate
# (the agent has the raw rows), so we try it first and strip it from the text.
# ---------------------------------------------------------------------------

_CHART_BLOCK_RE = re.compile(r"```chart\s*(\{.*?\})\s*```", re.DOTALL | re.IGNORECASE)


def split_chart_block(text: str) -> tuple[Optional[dict], str]:
    """
    Extract a ```chart {json}``` block from `text`.

    Returns (spec_or_None, text_without_block). The text is always returned so
    the raw JSON is never shown to the user, even if the JSON failed to parse.
    """
    if not text:
        return None, text or ""

    match = _CHART_BLOCK_RE.search(text)
    if not match:
        return None, text

    spec = None
    try:
        import json

        spec = _validate_spec(json.loads(match.group(1)))
    except Exception:  # noqa: BLE001
        spec = None

    cleaned = (text[: match.start()] + text[match.end():]).strip()
    return spec, cleaned


def build_viz_spec(text: str, llm=None) -> Optional[dict]:
    """
    Best-effort chart spec for an answer: try the fast markdown-table parser
    first, then fall back to the LLM (only when the text has >= 2 numbers, so
    we don't spend an LLM call on chit-chat).
    """
    spec = extract_viz_spec(text)
    if spec:
        return spec
    if llm is None:
        return None
    numbers = re.findall(r"-?\d[\d,]*\.?\d*", text or "")
    if len(numbers) < 2:
        return None
    return llm_extract_viz_spec(text, llm)
