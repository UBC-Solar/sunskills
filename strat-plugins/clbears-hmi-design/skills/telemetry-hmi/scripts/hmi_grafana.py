"""
hmi_grafana.py: build Grafana 9.5 dashboards that follow the telemetry-hmi method.

Every board dashboard gets the same skeleton:
  Row 1  "Health & faults"  link freshness, uptime, MCU health, one fault strip
  Row 2+ grouped data       trends with units and alarm bands, state timelines
  Last   "Raw / diagnostic" collapsed, for detail you only need when diagnosing

An overview (level 1 of Hollifield's display hierarchy) for several boards is one status_table(): a row per board, the
same columns for every board, colour only on a row that needs attention.

Colour discipline (see references/high-performance-hmi.md and faa-hf-std-001b.md):
  normal/OK/off = neutral grey, active/advisory = blue, caution = orange, fault = red.
  Red and orange are never used for anything but abnormal states. Every colour is
  paired with text (OK/FAULT, ON/OFF, mapped enum names) so colour is never the only cue.

Stdlib only. Typical use (see examples/sunlink_cascadia.py):

    from hmi_grafana import Board, Dash
    b = Board("TEL")
    d = Dash("PROD: TEL - Cascadia", uid="cascadia-prod-tel", tags=["cascadia"])
    d.row("Health & faults")
    d.add(b.freshness("TELTimeSinceBootup"), w=4)
    ...
    d.write("PROD_TEL_Cascadia.json")
"""
from __future__ import annotations

import json
from pathlib import Path

DATASOURCE = {"type": "influxdb", "uid": "P951FEA4DE68E13C5"}
BUCKET = "CAN_prod"

# Palette: one meaning per colour, at most 4 per screen in normal operation.
GREY = "#8e8e8e"       # normal / OK / off / no information
DARK = "#464c54"       # inactive fill in timelines
BLUE = "#5794f2"       # active / advisory (an input is on, a mode is engaged)
ORANGE = "#ff9830"     # caution / marginal
YELLOW = "#f2cc0c"     # a fault happened in the window shown but is not active now
RED = "#ff1a1a"        # fault / failure / out of limits (saturated: it must look angry)
TRANSPARENT = "transparent"

GRID_W = 24

# Text sizes (px) for compact() tiles. Grafana's auto-size shrinks the title until it is
# unreadable on a 2-column tile; these are the sizes a hand-built team dashboard settled on.
COMPACT_TITLE_PX = 12
COMPACT_VALUE_PX = 24

# Density is chosen per display from who reads it and how (SKILL.md, "Pick the density").
# Default panel size (w, h) in grid units by panel type; "*" is every other type.
#   roomy: read at a glance from a distance or while doing something else (the board dashboards)
#   dense: one reader responsible for many signals, close to the screen (an overview)
DENSITY = {
    "roomy": {"stat": (4, 5), "*": (8, 7)},
    "dense": {"stat": (3, 3), "*": (6, 5)},
}
# A panel header fits about 6.5 characters per grid column on a 1920 px screen (measured on
# Grafana 9.5 with the description icon shown), so stats narrower than this truncate their title.
MIN_TILE_W = 3

# The screen a dashboard is built for (SKILL.md, "Pick the device"). Device is separate from
# density: it sets what fits, density sets how much the reader wants in it.
#   laptop  1080p desktop or laptop: the 24-column grid as designed
#   ipad    landscape tablet (about 1180 px wide): the grid is kept, but a column is about 49 px,
#           so a stat needs 4 columns for its title
#   phone   Grafana 9.5 stacks every panel full width below 769 px and ignores x and w, so a
#           phone dashboard is one column whose panel order is the reading order
# fold_rows (rows seen without scrolling) is used by check_dashboard.py, which keeps its own copy.
DEVICES = {
    "laptop": {"min_tile_w": MIN_TILE_W, "sizes": None},
    "ipad": {"min_tile_w": 4, "sizes": {"stat": (6, 3), "*": (12, 6)}},
    "phone": {"min_tile_w": GRID_W, "sizes": {"stat": (GRID_W, 4), "*": (GRID_W, 8)}},
}


# ----------------------------------------------------------------------------- queries
def flux(measurement: str, cls: str, fields: list[str], agg: str = "mean",
         bucket: str = BUCKET, window: str = "v.windowPeriod", tail: str = "") -> str:
    """Flux query filtered by board (measurement), message (class tag) and signal(s).

    agg: "mean" for analog values, "last" for enums/counters, "max" for fault bits
    (so a one-sample fault is never averaged away inside a window).
    The result keeps only _time/_value/_field so series are named by signal.
    """
    field_expr = " or ".join(f'r["_field"] == "{f}"' for f in fields)
    return (
        f'from(bucket: "{bucket}")\n'
        f'  |> range(start: v.timeRangeStart, stop: v.timeRangeStop)\n'
        f'  |> filter(fn: (r) => r["_measurement"] == "{measurement}")\n'
        f'  |> filter(fn: (r) => r["class"] == "{cls}")\n'
        f'  |> filter(fn: (r) => {field_expr})\n'
        f'  |> aggregateWindow(every: {window}, fn: {agg}, createEmpty: false)\n'
        f'  |> keep(columns: ["_time", "_value", "_field"])\n'
        f'{tail}'
        f'  |> yield(name: "{agg}")'
    )


def divide(by: float) -> str:
    """A `tail` for flux()/q()/q_multi(): show a value stored in mV, mA or mW in V, A or kW."""
    return f'  |> map(fn: (r) => ({{r with _value: float(v: r._value) / {float(by)}}}))\n'


def target(query: str, ref: str = "A") -> dict:
    return {"datasource": DATASOURCE, "query": query, "refId": ref}


# ----------------------------------------------------------------------------- field config helpers
def steps(*pairs) -> dict:
    """steps((None, GREY), (2000, RED)) -> absolute thresholds."""
    return {"mode": "absolute", "steps": [{"color": c, "value": v} for v, c in pairs]}


def value_map(mapping: dict, unknown: bool = True) -> list:
    """{0: ("OK", GREY), 1: ("FAULT", RED)} -> Grafana value mappings.

    unknown=True adds a catch-all so a value outside the table reads "UNKNOWN <n>" in orange
    instead of a bare number (an undefined state is itself abnormal and must say so).
    """
    opts = {str(k): {"text": t, "color": c, "index": i} for i, (k, (t, c)) in enumerate(mapping.items())}
    maps = [{"type": "value", "options": opts}]
    if unknown:
        maps.append({"type": "range", "options": {"from": -1e12, "to": 1e12,
                                                  "result": {"text": "UNKNOWN", "color": ORANGE,
                                                             "index": len(opts)}}})
    return maps


OK_FAULT = {0: ("OK", GREY), 1: ("FAULT", RED)}
FAULT_STATES = {0: ("OK", GREY), 1: ("CLEARED", YELLOW), 2: ("FAULT", RED)}
OFF_ON = {0: ("OFF", DARK), 1: ("ON", BLUE)}
NO_YES = {0: ("NO", DARK), 1: ("YES", BLUE)}


def _defaults(unit: str, thresholds: dict | None = None, mappings: list | None = None,
              decimals: int | None = None, vmin=None, vmax=None, color_mode: str = "thresholds",
              custom: dict | None = None) -> dict:
    d = {
        "unit": unit,
        "noValue": "NO DATA",   # Grafana's default "No data" in value-sized text reads like a reading
        "color": {"mode": color_mode, **({"fixedColor": GREY} if color_mode == "fixed" else {})},
        "thresholds": thresholds or steps((None, GREY)),
        "mappings": mappings or [],
    }
    if decimals is not None:
        d["decimals"] = decimals
    if vmin is not None:
        d["min"] = vmin
    if vmax is not None:
        d["max"] = vmax
    if custom:
        d["custom"] = custom
    return d


def _panel(ptype: str, title: str, targets: list, defaults: dict, options: dict,
           description: str = "", overrides: list | None = None) -> dict:
    return {
        "type": ptype,
        "title": title,
        "description": description,
        "datasource": DATASOURCE,
        "targets": targets,
        "fieldConfig": {"defaults": defaults, "overrides": overrides or []},
        "options": options,
        "pluginVersion": "9.5.2",
    }


# ----------------------------------------------------------------------------- panel builders
def stat(title: str, query: str, unit: str, thresholds=None, mappings=None, decimals=None,
         description: str = "", sparkline: bool = True, vmin=None, vmax=None) -> dict:
    """Single value. Use for current state at a glance; prefer trend() when the history matters."""
    # Tiles fill with colour only when abnormal: normal grey becomes transparent, so a red
    # or orange tile is the only filled thing on the row.
    thresholds = thresholds or steps((None, GREY))
    for st in thresholds["steps"]:
        if st["color"] == GREY:
            st["color"] = TRANSPARENT
    for m in mappings or []:
        for r in ([m["options"]["result"]] if m["type"] in ("range", "regex", "special") else m["options"].values()):
            if r.get("color") in (GREY, DARK, BLUE):
                r["color"] = TRANSPARENT
    return _panel(
        "stat", title, [target(query)],
        _defaults(unit, thresholds, mappings, decimals, vmin, vmax),
        {
            "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
            "colorMode": "background_solid", "graphMode": "area" if sparkline else "none",
            "justifyMode": "auto", "orientation": "auto", "textMode": "auto",
        },
        description,
    )


LIMIT_WORDS = (("low", "min"), ("caution_low", "caution below"), ("caution_high", "caution"), ("high", "max"))


def limit_text(limits: dict | None) -> str:
    """{"caution_high": 95, "high": 100} -> "caution 95 · max 100", for a panel title.
    The reader should not need the description (or their memory) to know the limit."""
    return " · ".join(f"{word} {limits[key]:g}" for key, word in LIMIT_WORDS if limits and key in limits)


def with_limits(title: str, limits: dict | None) -> str:
    return f"{title} | {limit_text(limits)}" if limits else title


def limit_steps(limits: dict | None, normal: str = GREY) -> dict:
    """Thresholds from the same limits dict a trend takes: red outside low/high, orange in the caution bands."""
    limits = limits or {}
    pairs = [(None, RED), (limits["low"], normal)] if "low" in limits else [(None, normal)]
    if "caution_low" in limits:
        pairs[-1:] = [(pairs[-1][0], ORANGE), (limits["caution_low"], normal)]
    if "caution_high" in limits:
        pairs.append((limits["caution_high"], ORANGE))
    if "high" in limits:
        pairs.append((limits["high"], RED))
    return steps(*pairs)


def trend(title: str, queries: list[str] | str, unit: str, *, limits: dict | None = None,
          vmin=None, vmax=None, decimals=None, description: str = "", stack: bool = False,
          legend: bool = True) -> dict:
    """Time series with the alarm band drawn in (dashed line + light area beyond the limit).

    limits: {"low": 2000, "caution_low": 2100, "caution_high": 95, "high": 125} -> red below low /
            above high, orange in the caution bands. Normal range stays uncoloured. The limits
            are also written into the title ("... | caution 95 · max 125").
    Keep to <= 4 traces per panel (Wickens/Hollifield: more traces stop being readable at a glance).
    legend=False for a single-trace mini trend: the title already names the trace, and the
    legend row costs about a fifth of a 6-row panel.
    """
    if isinstance(queries, str):
        queries = [queries]
    custom = {
        "drawStyle": "line", "lineWidth": 2, "fillOpacity": 0, "showPoints": "never",
        "spanNulls": True, "axisPlacement": "auto", "axisLabel": "",
        "thresholdsStyle": {"mode": "dashed+area" if limits else "off"},
        "stacking": {"mode": "normal" if stack else "none", "group": "A"},
        "lineInterpolation": "linear", "gradientMode": "none", "barAlignment": 0,
        "scaleDistribution": {"type": "linear"}, "hideFrom": {"legend": False, "tooltip": False, "viz": False},
    }
    return _panel(
        "timeseries", with_limits(title, limits), [target(q, chr(65 + i)) for i, q in enumerate(queries)],
        _defaults(unit, limit_steps(limits, TRANSPARENT), None, decimals, vmin, vmax,
                  color_mode="palette-classic", custom=custom),
        {"legend": {"displayMode": "list", "placement": "bottom", "showLegend": legend,
                    "calcs": ["lastNotNull"]},
         "tooltip": {"mode": "multi", "sort": "none"}},
        description,
    )


def timeline(title: str, query, mapping: dict | None = None, description: str = "") -> dict:
    """State timeline for bits and enums; every state gets a word, not just a colour.

    Either one query + one mapping ({raw: (text, colour)}), or a list of (query, mapping)
    groups when signals in the same panel need different words (e.g. enum + flags).
    """
    groups = query if isinstance(query, list) else [(query, mapping)]
    targets, overrides = [], []
    for i, (q, m) in enumerate(groups):
        ref = chr(65 + i)
        targets.append(target(q, ref))
        if i:
            overrides.append({"matcher": {"id": "byFrameRefID", "options": ref},
                              "properties": [{"id": "mappings", "value": value_map(m)}]})
    return _panel(
        "state-timeline", title, targets,
        # colour mode must be "fixed": with "thresholds", Grafana 9.5 merges states by threshold
        # range ("-inf+") and ignores the value mappings.
        _defaults("none", steps((None, GREY)), value_map(groups[0][1]), color_mode="fixed",
                  custom={"fillOpacity": 80, "lineWidth": 0, "hideFrom": {"legend": False, "tooltip": False, "viz": False}}),
        {"showValue": "auto", "mergeValues": True, "alignValue": "left", "rowHeight": 0.85,
         "legend": {"displayMode": "list", "placement": "bottom", "showLegend": False},
         "tooltip": {"mode": "single", "sort": "none"}},
        description, overrides,
    )


def geomap(title: str, measurement: str, cls: str, lat: str, lon: str, description: str = "") -> dict:
    """Track of GPS fixes. Lat/lon are pivoted into one frame for the coords layer."""
    q = (
        f'from(bucket: "{BUCKET}")\n'
        f'  |> range(start: v.timeRangeStart, stop: v.timeRangeStop)\n'
        f'  |> filter(fn: (r) => r["_measurement"] == "{measurement}")\n'
        f'  |> filter(fn: (r) => r["class"] == "{cls}")\n'
        f'  |> filter(fn: (r) => r["_field"] == "{lat}" or r["_field"] == "{lon}")\n'
        f'  |> aggregateWindow(every: v.windowPeriod, fn: last, createEmpty: false)\n'
        f'  |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")\n'
        f'  |> keep(columns: ["_time", "{lat}", "{lon}"])\n'
        f'  |> yield(name: "track")'
    )
    p = _panel(
        "geomap", title, [target(q)],
        {"unit": "degree", "color": {"mode": "fixed", "fixedColor": BLUE}, "thresholds": steps((None, BLUE)),
         "mappings": [], "custom": {"hideFrom": {"legend": False, "tooltip": False, "viz": False}}},
        {
            "view": {"id": "fit", "lat": 0, "lon": 0, "zoom": 15, "allLayers": True, "lastOnly": False},
            "controls": {"showZoom": True, "mouseWheelZoom": False, "showAttribution": True},
            # OpenStreetMap tiles: the default CARTO basemap needs an API key offline/on the pit laptop
            "basemap": {"type": "xyz", "name": "OpenStreetMap",
                        "config": {"url": "https://tile.openstreetmap.org/{z}/{x}/{y}.png",
                                   "attribution": "OpenStreetMap contributors"}},
            "layers": [{
                "type": "route", "name": "Track", "tooltip": True,
                "location": {"mode": "coords", "latitude": lat, "longitude": lon},
                "config": {"style": {"color": {"fixed": BLUE}, "size": {"fixed": 3}, "opacity": 0.9}},
            }, {
                "type": "markers", "name": "Now", "tooltip": True,
                "location": {"mode": "coords", "latitude": lat, "longitude": lon},
                "filterData": {"id": "byRefId", "options": "A"},
                "config": {"showLegend": False, "style": {"color": {"fixed": BLUE}, "size": {"fixed": 6},
                                                          "symbol": {"fixed": "img/icons/marker/circle.svg", "mode": "fixed"}}},
            }],
            "tooltip": {"mode": "details"},
        },
        description,
    )
    return p


def units_flux(measurement: str, class_regex: str, prefix: str, suffix: str, label: str = "M",
               divide: float = 1.0, bucket: str = BUCKET) -> str:
    """Flux (no yield): the latest value of many identical units (e.g. solar strings).

    Signals named <prefix><n><suffix> with n from 0 become one series each, named <label>01,
    <label>02, ... (1-based and zero-padded so they sort), with the value divided by `divide`.
    """
    return (
        'import "strings"\n'
        f'from(bucket: "{bucket}")\n'
        f'  |> range(start: v.timeRangeStart, stop: v.timeRangeStop)\n'
        f'  |> filter(fn: (r) => r["_measurement"] == "{measurement}" and r["class"] =~ /{class_regex}/)\n'
        f'  |> filter(fn: (r) => r["_field"] =~ /^{prefix}[0-9]+{suffix}$/)\n'
        f'  |> last()\n'
        f'  |> map(fn: (r) => ({{r with n: int(v: strings.trimSuffix(v: strings.trimPrefix(v: r._field,'
        f' prefix: "{prefix}"), suffix: "{suffix}")) + 1, _value: float(v: r._value) / {float(divide)}}}))\n'
        f'  |> map(fn: (r) => ({{r with _field: (if r.n < 10 then "{label}0" else "{label}") + string(v: r.n)}}))\n'
        # _time is kept: without it Grafana names each series "_value <field>" instead of "<field>"
        f'  |> keep(columns: ["_time", "_value", "_field"])\n'
    )


def bars(title: str, units: str, unit: str, limits: dict | None = None, vmin=None, vmax=None,
         decimals=None, description: str = "") -> dict:
    """Many identical units side by side, so the odd one out is obvious (Hollifield's exception to
    'few traces'). Bars are grey and turn orange/red only past a limit: no gradient.

    units: Flux from units_flux().
    """
    q = units + '  |> group(columns: ["_field"])\n  |> yield(name: "units")'
    return _panel(
        "bargauge", with_limits(title, limits), [target(q)],
        _defaults(unit, limit_steps(limits), None, decimals, vmin, vmax),
        {"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
         "orientation": "vertical", "displayMode": "basic", "showUnfilled": True, "valueMode": "color",
         "minVizWidth": 0, "minVizHeight": 10, "text": {"titleSize": 11, "valueSize": 12}},
        description,
    )


def extremes(title: str, units: str, unit: str, limits: dict | None = None,
             spread_limits: dict | None = None, decimals=None, description: str = "") -> dict:
    """Lowest, highest, average and spread of many identical units, naming the culprit
    ("Lowest · M32"), so the reader does not have to hunt through the bars for it.

    units: Flux from units_flux(). spread_limits colour the Spread value on its own scale.
    """
    q = (
        "m = " + units.split("\n", 1)[1] + "  |> group()\n"
        'lo = m |> min() |> map(fn: (r) => ({r with _field: "Lowest · " + r._field}))\n'
        'hi = m |> max() |> map(fn: (r) => ({r with _field: "Highest · " + r._field}))\n'
        'av = m |> mean() |> map(fn: (r) => ({r with _field: "Average"}))\n'
        'sp = m |> spread() |> map(fn: (r) => ({r with _field: "Spread"}))\n'
        'union(tables: [lo, hi, av, sp])\n  |> map(fn: (r) => ({r with _time: now()}))\n'
        '  |> keep(columns: ["_time", "_value", "_field"])\n'
        '  |> group(columns: ["_field"])\n  |> yield(name: "extremes")'
    )
    p = stat(with_limits(title, limits), 'import "strings"\n' + q, unit, limit_steps(limits), decimals=decimals,
             sparkline=False, description=description)
    p["options"]["textMode"] = "value_and_name"
    p["options"]["text"] = {"titleSize": 13, "valueSize": 26}
    spread = limit_steps(spread_limits)
    for st in spread["steps"]:
        st["color"] = TRANSPARENT if st["color"] == GREY else st["color"]
    p["fieldConfig"]["overrides"] = [{"matcher": {"id": "byName", "options": "Spread"},
                                      "properties": [{"id": "thresholds", "value": spread}]}]
    return p


def text(title: str, markdown: str) -> dict:
    return {"type": "text", "title": title, "options": {"mode": "markdown", "content": markdown}}


def compact(panel: dict, value_px: int = COMPACT_VALUE_PX, title_px: int = COMPACT_TITLE_PX) -> dict:
    """Fix a stat's text sizes so it stays readable as a small tile (2-3 columns, 2-4 rows).

    Dense tiles need a short title too: about 7 px per character, so roughly 20 characters
    on a 2-column tile of a 1920 px screen.
    """
    if panel.get("type") != "stat":
        raise ValueError(f"compact() is for stat panels, got {panel.get('type')!r}")
    panel["options"]["text"] = {"titleSize": title_px, "valueSize": value_px}
    return panel


def _banner_panel(title: str, query: str, description: str, value_px: int = 28) -> dict:
    """Stat that shows one string: red for ACTIVE FAULT, orange for WARNING, blank when empty."""
    maps = [{"type": "regex", "options": {"pattern": "^ACTIVE FAULT.*", "result": {"color": RED, "index": 0}}},
            {"type": "regex", "options": {"pattern": "^WARNING.*", "result": {"color": ORANGE, "index": 1}}},
            {"type": "special", "options": {"match": "empty", "result": {"text": " ", "color": TRANSPARENT, "index": 2}}}]
    p = stat(title, query, "none", mappings=maps, sparkline=False, description=description)
    p["fieldConfig"]["defaults"]["noValue"] = " "    # an empty banner means all is well, not missing data
    p["options"]["reduceOptions"]["fields"] = "/.*/"
    p["options"]["text"] = {"valueSize": value_px}
    p["options"]["justifyMode"] = "center"
    p["options"]["textMode"] = "value"
    return p


BANNER_TAIL = (
    'f = if length(arr: act) > 0 then "ACTIVE FAULT: " + strings.joinStr(arr: act, v: ", ") else ""\n'
    'w = if length(arr: warn) > 0 then "WARNING: " + strings.joinStr(arr: warn, v: ", ") else ""\n'
    'msg = if f != "" and w != "" then f + "   |   " + w else f + w\n'
    'array.from(rows: [{_value: msg}]) |> yield(name: "banner")'
)


def _union(names: list[str]) -> str:
    """union() needs at least two streams; one stream is used as is."""
    return f'union(tables: [{", ".join(names)}])' if len(names) > 1 else names[0]


STATUS_COLOURS = {"OK": TRANSPARENT, "WARNING": ORANGE, "FAULT": RED, "LINK LOST": RED, "NO DATA": ORANGE}
NO_LABELS = '{key: "", value: ""}'
# (Board, Status) column widths in px. Narrow leaves about 190 px of a 390 px phone for
# "What is wrong" (Grafana 9.5 table cells do not wrap, so that column is what gets cut).


def status_table_h(n_boards: int) -> int:
    """Grid rows a status table needs. A large cell is about 1.2 grid rows, so 4 for the title and
    header plus one per board clipped the 7th board (screenshot 2026-12-08); 3 boards fit in 7, 7 in 12."""
    return 4 + n_boards + n_boards // 5


STATUS_W = {"wide": (110, 160), "narrow": (64, 104)}
REBOOT_WARN_S = 60.0   # a board that booted less than this long ago is flagged (same as the banner)


def _board_status_flux(i: int, e: dict, stale_s: float) -> str:
    """Flux for one board: defines s{i} (status word), x{i} (what is wrong), age{i}, up{i}.

    e: {"board": Board, "cls", "fields", "heartbeat", "warnings" (optional), "labels" (optional),
        "uptime": False when the heartbeat signal is a counter, not seconds since boot}.
    """
    b = e["board"]
    pairs = ", ".join(f'{{key: "{k}", value: "{v}"}}' for k, v in (e.get("labels") or {}).items()
                      if k in e["fields"])
    # dict.fromList cannot infer its type from an empty list, so no labels means one unused pair
    out = [f'n{i} = dict.fromList(pairs: [{pairs or NO_LABELS}])\n',
           f'a{i} = ' + b._fault_state(e["cls"], e["fields"]) +
           '  |> last()\n  |> group()\n  |> filter(fn: (r) => r._value == 2)\n'
           f'  |> map(fn: (r) => ({{r with _field: dict.get(dict: n{i}, key: r._field, default: r._field)}}))\n'
           '  |> findColumn(fn: (key) => true, column: "_field")\n']
    checks = e.get("warnings") or []
    for j, c in enumerate(checks):
        out.append(b._check(f"c{i}_{j}", c))
    if checks:
        out.append(f'w{i} = strings.joinStr(arr: {_union([f"c{i}_{j}" for j in range(len(checks))])} |> group()'
                   ' |> filter(fn: (r) => r._value != "")'
                   ' |> findColumn(fn: (key) => true, column: "_value"), v: ", ")\n')
    else:
        out.append(f'w{i} = ""\n')
    out.append(
        f'h{i} = from(bucket: "{BUCKET}")\n  |> range(start: -1h)\n'
        f'  |> filter(fn: (r) => r["_measurement"] == "{b.name}" and r["class"] == "{e["heartbeat"]}")\n'
        '  |> last()\n  |> group()\n  |> findRecord(fn: (key) => true, idx: 0)\n'
        f'age{i} = if exists h{i}._time then float(v: uint(v: now()) - uint(v: h{i}._time)) / 1000000000.0'
        ' else debug.null(type: "float")\n'
        # uptime of a board that stopped talking is stale, so it is blanked
        f'up{i} = if {"true" if e.get("uptime", True) else "false"} and exists age{i} and age{i} <= {stale_s}'
        f' then float(v: h{i}._value) else debug.null(type: "float")\n'
        f'r{i} = if exists up{i} and up{i} < {REBOOT_WARN_S} then "rebooted " + string(v: int(v: up{i})) + " s ago"'
        ' else ""\n'
        f'f{i} = strings.joinStr(arr: a{i}, v: ", ")\n'
        f's{i} = if not exists age{i} then "NO DATA" else if age{i} > {stale_s} then "LINK LOST"'
        f' else if f{i} != "" then "FAULT" else if w{i} != "" or r{i} != "" then "WARNING" else "OK"\n'
        f'x{i} = if not exists age{i} then "no frames in the last hour"'
        f' else if age{i} > {stale_s} then "no frames received (see Link)"'
        f' else strings.joinStr(arr: array.filter(arr: [f{i}, w{i}, r{i}], fn: (x) => x != ""), v: "; ")\n')
    return "".join(out)


def _status_overrides(narrow: bool = False) -> list:
    def col(name: str, *props) -> dict:
        return {"matcher": {"id": "byName", "options": name},
                "properties": [{"id": k, "value": v} for k, v in props]}
    words = {w: {"text": w, "color": c, "index": i} for i, (w, c) in enumerate(STATUS_COLOURS.items())}
    return [
        col("Board", ("custom.width", STATUS_W["narrow" if narrow else "wide"][0]),
            ("links", [{"title": "Open the ${__data.fields.Board} dashboard",
                        "url": "/d/${__data.fields.uid}?${__url_time_range}"}])),
        col("Status", ("custom.width", STATUS_W["narrow" if narrow else "wide"][1]), ("mappings", [{"type": "value", "options": words}]),
            ("custom.cellOptions", {"type": "color-background", "mode": "basic"})),
        col("Link", ("unit", "s"), ("decimals", 1), ("custom.width", 120)),
        col("Uptime", ("unit", "s"), ("decimals", 0), ("custom.width", 120)),
        col("uid", ("custom.hidden", True)),
    ]


def status_table(title: str, entries: list[dict], stale_s: float = 3.0, description: str = "",
                 hide: tuple[str, ...] = (), narrow: bool = False) -> dict:
    """Level-1 overview of several boards: one row per board, the same columns for every board.

    Columns: Board (links to entries[i]["uid"]), Status (OK / WARNING / FAULT / LINK LOST /
    NO DATA; the only coloured cell), What is wrong (active fault bits, then warnings), Link
    (s since the last heartbeat), Uptime. It replaces a banner: with several boards a banner
    becomes one long sentence, while a table keeps each board's problems on its own line.
    Height: status_table_h(len(entries)), or the last row is clipped.

    entries: [{"board": Board, "uid": dashboard uid, "cls", "fields", "heartbeat",
               "warnings" (optional, as Board.fault_banner), "labels" (optional {bit: short name})}]
    hide: columns to drop on a narrow screen (a phone keeps Board, Status, What is wrong).
    narrow: slimmer Board and Status columns, for a phone.
    """
    rows = ", ".join(
        f'{{Board: "{e["board"].name}", Status: s{i}, "What is wrong": x{i}, Link: age{i}, Uptime: up{i},'
        f' uid: "{e["uid"]}"}}' for i, e in enumerate(entries))
    q = ('import "array"\nimport "dict"\nimport "strings"\nimport "internal/debug"\n' +
         "".join(_board_status_flux(i, e, stale_s) for i, e in enumerate(entries)) +
         f'array.from(rows: [{rows}]) |> yield(name: "status")')
    panel = {
        "type": "table", "title": title, "datasource": DATASOURCE, "targets": [target(q)],
        "description": (description + " " if description else "") +
                       f"Status per board. LINK LOST: no heartbeat for {stale_s:g} s. FAULT: a firmware fault "
                       "bit is set now. WARNING: something is wrong that is not a fault bit, or the board "
                       f"booted less than {REBOOT_WARN_S:g} s ago. Click a board name to open its dashboard.",
        "fieldConfig": {"defaults": {"custom": {"align": "left", "filterable": False},
                                     "color": {"mode": "thresholds"}, "thresholds": steps((None, GREY)),
                                     "mappings": []},
                        "overrides": _status_overrides(narrow)},
        "options": {"showHeader": True, "cellHeight": "lg", "footer": {"show": False}},
        "pluginVersion": "9.5.2",
    }
    if hide:
        panel["transformations"] = [{"id": "organize", "options": {"excludeByName": {c: True for c in hide}}}]
    return panel

# ----------------------------------------------------------------------------- board helper
class Board:
    """Shortcuts for one CAN node (InfluxDB measurement = DBC sender)."""

    def __init__(self, name: str):
        self.name = name

    def q(self, cls: str, fields, agg: str = "mean", **kw) -> str:
        return flux(self.name, cls, [fields] if isinstance(fields, str) else list(fields), agg, **kw)

    def q_multi(self, pairs: list[tuple[str, str]], agg: str = "mean", tail: str = "") -> str:
        """One query over signals from different messages: [(class, field), ...]."""
        cond = " or ".join(f'(r["class"] == "{c}" and r["_field"] == "{f}")' for c, f in pairs)
        return (
            f'from(bucket: "{BUCKET}")\n'
            f'  |> range(start: v.timeRangeStart, stop: v.timeRangeStop)\n'
            f'  |> filter(fn: (r) => r["_measurement"] == "{self.name}")\n'
            f'  |> filter(fn: (r) => {cond})\n'
            f'  |> aggregateWindow(every: v.windowPeriod, fn: {agg}, createEmpty: false)\n'
            f'  |> keep(columns: ["_time", "_value", "_field"])\n'
            f'{tail}'
            f'  |> yield(name: "{agg}")'
        )

    def t(self, signal: str, unit_label: str = "") -> str:
        """Panel title per docs/GRAFANA.md: '<BOARD>: <Signal> (<unit>)'."""
        return f"{self.name}: {signal}" + (f" ({unit_label})" if unit_label else "")

    def freshness(self, heartbeat_cls: str, stale_s: float = 3.0, title: str | None = None) -> dict:
        """Seconds since this board's last heartbeat frame. Red once the link is stale.
        title: a shorter panel title for a compact() tile."""
        q = (
            f'from(bucket: "{BUCKET}")\n'
            f'  |> range(start: -1h)\n'
            f'  |> filter(fn: (r) => r["_measurement"] == "{self.name}")\n'
            f'  |> filter(fn: (r) => r["class"] == "{heartbeat_cls}")\n'
            f'  |> last()\n'
            f'  |> map(fn: (r) => ({{_time: r._time, _field: "Last frame",'
            f' _value: float(v: uint(v: now()) - uint(v: r._time)) / 1000000000.0}}))\n'
            f'  |> yield(name: "age")'
        )
        return stat(title or self.t("Link", "s since last frame"), q, "s", steps((None, GREY), (stale_s, RED)),
                    decimals=1, sparkline=False,
                    description=f"Time since the last {heartbeat_cls} frame reached InfluxDB (looks back 1 h). "
                                f"Red after {stale_s:g} s: the board, CAN or the radio link is down.")

    def uptime(self, cls: str, field: str) -> dict:
        return stat(self.t("Uptime", "s"), self.q(cls, field, "last"), "s", decimals=0,
                    description=f"{field}: seconds since boot. A drop to ~0 means the board reset.")

    def _fault_state(self, cls: str, fields: list[str]) -> str:
        """Flux (no yield): per signal 0 = OK, 1 = CLEARED (faulted earlier in range), 2 = FAULT now."""
        field_expr = " or ".join(f'r["_field"] == "{f}"' for f in fields)
        return (
            f'from(bucket: "{BUCKET}")\n'
            f'  |> range(start: v.timeRangeStart, stop: v.timeRangeStop)\n'
            f'  |> filter(fn: (r) => r["_measurement"] == "{self.name}")\n'
            f'  |> filter(fn: (r) => r["class"] == "{cls}")\n'
            f'  |> filter(fn: (r) => {field_expr})\n'
            f'  |> aggregateWindow(every: v.windowPeriod, fn: max, createEmpty: false)\n'
            f'  |> keep(columns: ["_time", "_value", "_field"])\n'
            f'  |> toInt()\n'
            f'  |> duplicate(column: "_value", as: "now")\n'
            f'  |> cumulativeSum(columns: ["_value"])\n'
            f'  |> map(fn: (r) => ({{_time: r._time, _field: r._field,'
            f' _value: if r.now > 0 then 2 else if r._value > 0 then 1 else 0}}))\n'
        )

    def _check(self, name: str, c: dict) -> str:
        """Flux for one warning check -> a table with one string _value ('' when fine).

        c = {"cls", "field", "when": Flux bool on r._value, "text": label,
             "show": "int" | "float1" | None (append the value), "unit": str, "range": "-1h" (optional)}
        """
        start = c.get("range", "v.timeRangeStart")
        stop = "now()" if "range" in c else "v.timeRangeStop"
        if c.get("show") == "int":
            val = '": " + string(v: int(v: r._value)) + "' + c.get("unit", "") + '"'
        elif c.get("show") == "float1":
            val = '": " + string(v: float(v: int(v: float(v: r._value) * 10.0)) / 10.0) + "' + c.get("unit", "") + '"'
        else:
            val = '""'
        return (
            f'{name} = from(bucket: "{BUCKET}")\n'
            f'  |> range(start: {start}, stop: {stop})\n'
            f'  |> filter(fn: (r) => r["_measurement"] == "{self.name}" and r["class"] == "{c["cls"]}"'
            f' and r["_field"] == "{c["field"]}")\n'
            f'  |> last()\n'
            # '{r with ...}' + keep: a map that builds a fresh record from constants returns no
            # rows in this Flux version (plain-label checks silently never fired).
            f'  |> map(fn: (r) => ({{r with _value: if {c["when"]} then "{c["text"]}" + {val} else ""}}))\n'
            f'  |> keep(columns: ["_value"])\n'
        )

    def _link_check(self, name: str, heartbeat_cls: str, stale_s: float = 3.0) -> str:
        """Warning when the board's heartbeat is older than stale_s, or it rebooted < 60 s ago."""
        return (
            f'{name} = from(bucket: "{BUCKET}")\n'
            f'  |> range(start: -1h)\n'
            f'  |> filter(fn: (r) => r["_measurement"] == "{self.name}" and r["class"] == "{heartbeat_cls}")\n'
            f'  |> last()\n'
            f'  |> map(fn: (r) => ({{r with _value:\n'
            f'      if float(v: uint(v: now()) - uint(v: r._time)) / 1000000000.0 > {stale_s} then "{self.name} link lost"\n'
            f'      else if float(v: r._value) < 60.0 then "{self.name} rebooted " + string(v: int(v: r._value)) + " s ago"\n'
            f'      else ""}}))\n'
            f'  |> keep(columns: ["_value"])\n'
        )

    def fault_banner(self, cls: str, fields: list[str], warnings: list[dict] | None = None,
                     heartbeat: str | None = None) -> dict:
        """Full-width bar for peripheral vision.

        Red 'ACTIVE FAULT: <bits>' while a fault bit is set (plus any warnings after it);
        orange 'WARNING: <conditions>' when something is wrong that isn't a fault bit (no GPS
        satellites, link lost, sensor not reading, value in its caution band...); blank otherwise.
        """
        warnings = warnings or []
        parts = ['import "array"\nimport "strings"\n',
                 'st = ' + self._fault_state(cls, fields) + '  |> last()\n  |> group()\n',
                 'act = st |> filter(fn: (r) => r._value == 2) |> findColumn(fn: (key) => true, column: "_field")\n']
        names = []
        if heartbeat:
            parts.append(self._link_check("wl", heartbeat)); names.append("wl")
        for i, c in enumerate(warnings):
            parts.append(self._check(f"w{i}", c)); names.append(f"w{i}")
        if names:
            # group() merges the per-check tables (findColumn only reads the first table);
            # union() needs at least two streams.
            src = f'union(tables: [{", ".join(names)}])' if len(names) > 1 else names[0]
            parts.append(f'warn = {src} |> group() |> filter(fn: (r) => r._value != "")'
                         f' |> findColumn(fn: (key) => true, column: "_value")\n')
        else:
            parts.append('warn = []\n')
        parts.append(BANNER_TAIL)
        desc = ("Red: a fault bit is set now (names listed). Orange: something is wrong that is not a fault "
                "bit: " + "; ".join([f"{self.name} link lost / rebooted"] * bool(heartbeat) +
                                     [c["text"] for c in warnings]) + ". Blank when everything is normal.")
        return _banner_panel(self.t("Fault banner"), "".join(parts), desc)

    def faults(self, cls: str, fields: list[str], title: str = "Faults", description: str = "") -> dict:
        """Fault strip. Each row: OK (grey) until the signal faults, FAULT (red) while it is set,
        then CLEARED (yellow) for the rest of the time range shown, so a past fault stays visible
        without a separate status tile."""
        q = self._fault_state(cls, fields) + '  |> yield(name: "fault_state")'
        return timeline(self.t(title), q, FAULT_STATES,
                        (description + " " if description else "") +
                        "Per row: OK, FAULT (red) while set, CLEARED (yellow) once it has faulted in the "
                        "time range shown. Zoom the time range past an old fault to clear the yellow.")

    def raw_table(self) -> dict:
        """Every signal this board sent in the time range: latest value, message and time.
        For bench work and bug reports (which signal read what, when)."""
        q = (
            f'from(bucket: "{BUCKET}")\n'
            f'  |> range(start: v.timeRangeStart, stop: v.timeRangeStop)\n'
            f'  |> filter(fn: (r) => r["_measurement"] == "{self.name}")\n'
            f'  |> last()\n'
            f'  |> toFloat()\n'
            f'  |> keep(columns: ["_time", "class", "_field", "_value"])\n'
            f'  |> group()\n'
            f'  |> sort(columns: ["class", "_field"])\n'
            f'  |> rename(columns: {{class: "Message", _field: "Signal", _value: "Latest value", _time: "Received"}})\n'
            f'  |> yield(name: "raw")'
        )
        return {
            "type": "table", "title": self.t("All signals (latest raw values)"),
            "description": "Every signal this board sent in the time range, decoded with the DBC: latest value "
                           "and when it arrived. Use for bench checks and when filing a bug.",
            "datasource": DATASOURCE, "targets": [target(q)],
            "fieldConfig": {"defaults": {"unit": "none", "custom": {"align": "auto", "filterable": True},
                                         "color": {"mode": "thresholds"}, "thresholds": steps((None, GREY)),
                                         "mappings": []},
                            "overrides": [{"matcher": {"id": "byName", "options": "Received"},
                                           "properties": [{"id": "unit", "value": "dateTimeAsLocal"}]}]},
            "options": {"showHeader": True, "cellHeight": "sm", "footer": {"show": False},
                        "sortBy": [{"displayName": "Message", "desc": False}]},
            "pluginVersion": "9.5.2",
        }

    def fault_block(self, d: "Dash", cls: str, fields: list[str], w: int = 24, h: int = 6, description: str = ""):
        d.add(self.faults(cls, fields, description=description), w=w, h=h)


# ----------------------------------------------------------------------------- dashboard layout
class Dash:
    """Flow layout: panels are placed left to right, wrapping at 24 columns; row() starts a band."""

    def __init__(self, title: str, uid: str, tags: list[str] | None = None, description: str = "",
                 refresh: str = "1s", time_from: str = "now-5m", density: str = "roomy",
                 device: str = "laptop"):
        if density not in DENSITY:
            raise ValueError(f"density must be one of {sorted(DENSITY)}, got {density!r}")
        if device not in DEVICES:
            raise ValueError(f"device must be one of {sorted(DEVICES)}, got {device!r}")
        self.density = density
        self.device = device
        # The device is a tag, so the "boards" link (which matches all tags) stays on one device
        # and check_dashboard.py knows which screen to check against. Phone and iPad get no links bar:
        # it took the top of the screen, and one "back to pit" button (link_to) was more intuitive
        # (Christopher, 2026-12-08); the pit status table is the way into each board.
        tags = list(tags or []) + ([device] if device != "laptop" else [])
        self.d = {
            "title": title, "uid": uid, "tags": tags, "description": description,
            "editable": True, "graphTooltip": 1, "fiscalYearStartMonth": 0, "liveNow": False,
            "refresh": refresh, "schemaVersion": 38, "version": 1, "style": "dark",
            "time": {"from": time_from, "to": "now"}, "timepicker": {}, "timezone": "",
            "templating": {"list": []}, "annotations": {"list": []},
            "links": [{"title": "Cascadia boards", "type": "dashboards", "tags": tags,
                       "asDropdown": False, "includeVars": False, "keepTime": True, "icon": "external link",
                       "targetBlank": False}] if device == "laptop" else [],
            "panels": [],
        }
        self.x = self.y = 0
        self.row_h = 0
        self.next_id = 1
        self._open_row = None

    def _place(self, panel: dict, w: int, h: int):
        if self.x + w > GRID_W:
            self.x, self.y = 0, self.y + self.row_h
            self.row_h = 0
        panel["gridPos"] = {"x": self.x, "y": self.y, "w": w, "h": h}
        panel["id"] = self.next_id
        self.next_id += 1
        self.x += w
        self.row_h = max(self.row_h, h)

    def row(self, title: str, collapsed: bool = False):
        self.newline()
        r = {"type": "row", "title": title, "collapsed": collapsed, "panels": [],
             "gridPos": {"x": 0, "y": self.y, "w": 24, "h": 1}, "id": self.next_id}
        self.next_id += 1
        self.d["panels"].append(r)
        self._open_row = r if collapsed else None
        self.y += 1

    def link_to(self, title: str, uid: str) -> None:
        """One button in the dashboard's link bar that opens the dashboard with this uid, keeping
        the time range. On a phone or iPad it is the way back to the overview (no boards list there)."""
        self.d["links"].append({"title": title, "type": "link", "url": f"/d/{uid}", "keepTime": True,
                                "asDropdown": False, "includeVars": False, "targetBlank": False,
                                "icon": "dashboard", "tags": [], "tooltip": ""})

    def newline(self):
        if self.x:
            self.x, self.y = 0, self.y + self.row_h
            self.row_h = 0

    def add(self, panel: dict, w: int | None = None, h: int | None = None, below: bool = False,
            beside: bool = False):
        """below=True stacks the panel under the previous one in the same column; beside=True puts
        it to the right of the previous one at the same height. Use both to fill the space next to a
        tall panel (a map), where the flow layout would otherwise leave a hole.

        w and h default to the dashboard's density. On a dense dashboard, stats get fixed
        text sizes (compact()) unless the caller already set them.
        """
        dev = DEVICES[self.device]
        sizes = dev["sizes"] or DENSITY[self.density]
        dw, dh = sizes.get(panel.get("type"), sizes["*"])
        w, h = w or dw, h or dh
        if self.device == "phone":           # one column: every panel full width, in the order added
            w, below, beside = GRID_W, False, False
        if panel.get("type") == "stat":
            if w < dev["min_tile_w"]:
                raise ValueError(f"stat '{panel.get('title')}' is {w} columns wide; its title needs "
                                 f"{dev['min_tile_w']} on a {self.device}")
            if self.density == "dense" and "text" not in panel["options"]:
                compact(panel)
        prev = (self._open_row["panels"] if self._open_row else self.d["panels"])[-1] if below or beside else None
        if prev and "gridPos" in prev:
            g = prev["gridPos"]
            x, y = (g["x"] + g["w"], g["y"]) if beside else (g["x"], g["y"] + g["h"])
            if x + w > GRID_W:
                raise ValueError(f"'{panel.get('title')}' does not fit beside the previous panel")
            panel["gridPos"] = {"x": x, "y": y, "w": w, "h": h}
            panel["id"] = self.next_id
            self.next_id += 1
            self.row_h = max(self.row_h, y + h - self.y)
        else:
            self._place(panel, w, h)
        (self._open_row["panels"] if self._open_row else self.d["panels"]).append(panel)
        return panel

    def json(self) -> dict:
        return self.d

    def write(self, path: str | Path):
        Path(path).write_text(json.dumps(self.d, indent=2) + "\n")
