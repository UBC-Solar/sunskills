#!/usr/bin/env python3
"""
check_dashboard.py: lint Grafana dashboard JSON against a DBC and the telemetry-hmi rules.

Usage:
  python check_dashboard.py --dbc path/to/car.dbc dashboard.json [more.json ...]

Checks (ERROR fails the run, WARN is advisory):
  ERROR  a query filters a _field that the DBC doesn't define for that _measurement (DBC sender)
  ERROR  a query filters a class (message name) that isn't in the DBC, or isn't sent by that board
  ERROR  a numeric panel (stat/timeseries/gauge/bargauge) has no unit
  ERROR  dashboard uid missing, or title not '<BUCKETS>: <TITLE> - <CAR>' (sunlink docs/GRAFANA.md)
  WARN   panel title not '<BOARD>: <Signal>'
  WARN   a time series has more than 4 traces (glanceability; constant limit lines don't count)
  WARN   a state timeline / stat on an enum has no value mappings (colour or number as the only cue)
  WARN   red/orange used in a threshold base step (alarm colours reserved for abnormal states)
  WARN   empty grid cells on the first screen (density: the first screen should be full)
  WARN   more than 12 panels in one section (between row headers, or the whole dashboard when
         it has none): nobody can find where to look first
  WARN   a stat narrower than 3 columns (its panel title truncates), or a 3-column stat
         without fixed text sizes (use compact() or Dash(density="dense"))
  Device: a dashboard tagged "phone" or "ipad" (Dash(device=...)) is checked against that
  screen's fold, and on a phone every panel must be full width (Grafana stacks them anyway).

Needs cantools (pip install cantools).
"""
import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

try:
    import cantools
except ImportError:  # pragma: no cover
    sys.exit("check_dashboard.py needs cantools: pip install cantools")

NUMERIC = {"stat", "timeseries", "gauge", "bargauge"}
ALARM_COLORS = {"red", "orange", "#f2495c", "#ff9830", "dark-red", "semi-dark-red"}
TITLE_RE = re.compile(r"^[A-Z_, ]+: .+ - [A-Za-z]+$")
PANEL_RE = re.compile(r"^[A-Za-z0-9_ ]+: .+")
GRID_W = 24
# Grid rows visible without scrolling on a 1080p screen: Grafana draws 30 px rows with an
# 8 px gap (GRID_CELL_HEIGHT / GRID_CELL_VMARGIN), and browser plus Grafana chrome take about 200 px.
FOLD_ROWS = 22
SMALL_TILE_W = 3
# Same arithmetic for the other screens (judgement, checked on screenshots in Chrome device mode):
#   ipad   1180 x 820 landscape Safari: (820 - about 210 px chrome) / 38 = 16
#   phone  390 x 844 portrait Safari:   (844 - about 300 px chrome) / 38 = 14
FOLD_ROWS_BY_DEVICE = {"laptop": FOLD_ROWS, "ipad": 16, "phone": 14}
# Panels one named section can hold before it stops being readable at a glance. Judgement, from
# two displays: the 31-panel Cascadia overview with no sections "could not be parsed", while a
# hand-built team dashboard reads well with 37 panels because no section of it has more than 12.
OVERVIEW_MAX_PANELS = 12


def dbc_index(path):
    db = cantools.database.load_file(str(path), strict=False)
    by_sender = defaultdict(set)          # sender -> {signal}
    msg_sender = {}                       # message -> {senders}
    msg_signals = {}
    for m in db.messages:
        senders = set(m.senders or ["Vector__XXX"])
        msg_sender[m.name] = senders
        msg_signals[m.name] = {s.name for s in m.signals}
        for s in senders:
            by_sender[s].update(msg_signals[m.name])
    return by_sender, msg_sender, msg_signals


def iter_panels(panels):
    for p in panels:
        if p.get("type") == "row":
            yield from iter_panels(p.get("panels", []))
        else:
            yield p


def empty_cells_above_fold(panels: list[dict], fold: int = FOLD_ROWS) -> int:
    """Grid cells left empty on the first screen, down to the fold or the last panel if higher."""
    boxes = [p["gridPos"] for p in panels if "gridPos" in p]
    if not boxes:
        return 0
    bottom = min(fold, max(g["y"] + g["h"] for g in boxes))
    used = set()
    for g in boxes:
        used.update((x, y) for x in range(g["x"], g["x"] + g["w"])
                    for y in range(g["y"], min(g["y"] + g["h"], bottom)))
    return GRID_W * bottom - len(used)


def section_sizes(panels: list[dict]) -> dict[str, int]:
    """Panels per section. A row header starts a section; panels before the first header are 'top'."""
    sizes = {"top": 0}
    current = "top"
    for p in sorted(panels, key=lambda p: (p.get("gridPos", {}).get("y", 0), p.get("gridPos", {}).get("x", 0))):
        if p.get("type") == "row":
            current = p.get("title", "row")
            sizes[current] = len(p.get("panels", []))      # a collapsed row keeps its panels inside
        else:
            sizes[current] += 1
    return sizes


def eq_values(query, key):
    return re.findall(r'r\["%s"\]\s*==\s*"([^"]+)"|r\.%s\s*==\s*"([^"]+)"' % (key, key), query)


def flat(matches):
    return [a or b for a, b in matches]


def check(path, by_sender, msg_sender, msg_signals):
    errs, warns = [], []
    d = json.loads(Path(path).read_text())
    name = Path(path).name
    if not d.get("uid"):
        errs.append("dashboard has no fixed uid")
    if not TITLE_RE.match(d.get("title", "")):
        errs.append(f"dashboard title '{d.get('title')}' is not '<BUCKETS>: <TITLE> - <CAR>'")

    device = next((t for t in ("phone", "ipad") if t in d.get("tags", [])), "laptop")
    fold = FOLD_ROWS_BY_DEVICE[device]
    gaps = empty_cells_above_fold(d.get("panels", []), fold)
    if gaps:
        warns.append(f"{gaps} empty grid cells on the first screen (top {fold} rows)")
    if device == "phone":
        narrow = [p.get("title", "") for p in iter_panels(d.get("panels", [])) if p.get("gridPos", {}).get("w") != GRID_W]
        if narrow:
            warns.append(f"{len(narrow)} panels not full width on a phone dashboard (Grafana stacks them, so "
                         f"design the column you will see): {', '.join(narrow[:3])}")

    for section, size in section_sizes(d.get("panels", [])).items():
        if size > OVERVIEW_MAX_PANELS:
            warns.append(f"{size} panels in section '{section}' (keep to {OVERVIEW_MAX_PANELS}: split it "
                         "under row headers, or merge same-shaped values into one table or timeline)")

    n = 0
    for p in iter_panels(d.get("panels", [])):
        n += 1
        title = p.get("title", "")
        ptype = p.get("type")
        where = f"[{ptype}] '{title}'"
        if ptype == "text":
            continue
        if not PANEL_RE.match(title):
            warns.append(f"{where}: title not '<BOARD>: <Signal>'")
        defaults = p.get("fieldConfig", {}).get("defaults", {})
        mappings = defaults.get("mappings") or []
        if ptype in NUMERIC and not defaults.get("unit") and not mappings:
            errs.append(f"{where}: numeric panel without a unit")
        steps = defaults.get("thresholds", {}).get("steps", [])
        if steps and steps[0].get("value") is None and str(steps[0].get("color", "")).lower() in ALARM_COLORS \
                and len(steps) == 1:
            warns.append(f"{where}: alarm colour used as the only/normal colour")
        width = p.get("gridPos", {}).get("w", GRID_W)
        if ptype == "stat" and width < SMALL_TILE_W:
            warns.append(f"{where}: {width} columns wide, the panel title will truncate (use {SMALL_TILE_W})")
        elif ptype == "stat" and width == SMALL_TILE_W and "text" not in p.get("options", {}):
            warns.append(f"{where}: small stat without fixed text sizes (use compact())")
        if ptype == "state-timeline" and not mappings:
            warns.append(f"{where}: state timeline without value mappings (no words for states)")

        traces = 0
        for t in p.get("targets", []):
            q = t.get("query", "")
            meas = flat(eq_values(q, "_measurement"))
            classes = flat(eq_values(q, "class"))
            fields = flat(eq_values(q, "_field"))
            if "from(bucket" not in q:
                continue        # a constant built with array.from(): a limit line, not a trace
            traces += max(1, len(fields)) if "pivot(" not in q else 1
            for c in classes:
                if c not in msg_signals:
                    errs.append(f"{where}: class '{c}' is not a message in the DBC")
                elif meas and not (set(meas) & msg_sender[c]):
                    errs.append(f"{where}: message '{c}' is not sent by {meas} (DBC senders {sorted(msg_sender[c])})")
            for f in fields:
                if classes:
                    if not any(f in msg_signals.get(c, set()) for c in classes):
                        errs.append(f"{where}: field '{f}' is not a signal of {classes}")
                elif meas:
                    if not any(f in by_sender.get(m, set()) for m in meas):
                        errs.append(f"{where}: field '{f}' is not sent by {meas} in the DBC")
                else:
                    warns.append(f"{where}: query has no _measurement/class filter for field '{f}'")
        if ptype == "timeseries" and traces > 4:
            warns.append(f"{where}: {traces} traces (keep <= 4 per trend)")
    return name, n, errs, warns


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dbc", required=True)
    ap.add_argument("dashboards", nargs="+")
    a = ap.parse_args()
    idx = dbc_index(a.dbc)
    failed = False
    for path in a.dashboards:
        name, n, errs, warns = check(path, *idx)
        status = "FAIL" if errs else "OK"
        print(f"{status}: {name} ({n} panels, {len(errs)} errors, {len(warns)} warnings)")
        for e in errs:
            print(f"  ERROR {e}")
        for w in warns:
            print(f"  WARN  {w}")
        failed |= bool(errs)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
