---
name: telemetry-hmi
description: Design, generate or review telemetry displays for UBC Solar (sunlink Grafana dashboards, the DRD driver LCD, Sunglasses strategy views) using situation-awareness and high-performance-HMI principles. Includes a Grafana dashboard generator with one consistent board layout, a linter that checks dashboard JSON against the car's DBC, and a live check that every panel returns data. Starts by asking the people who will use the display about their goals, situation and limits. Use when asked to build, rebuild, clean up, review or "make readable" a dashboard, panel or display, or to port dashboards to a new car/DBC.
---

# Telemetry HMI

A display is good when the person glancing at it knows, in a second or two, **whether
anything needs attention, what, and where it is heading**. Everything here serves that.
The method distils four sources (summaries in `references/`):

| Source | What we take from it |
|---|---|
| Endsley 1995, situation awareness (`references/endsley-situation-awareness.md`) | Design from the reader's goals: perception, then comprehension, then projection. Keep a global overview always visible, put critical cues in salient places, show data integrated into information |
| Hollifield & Perez 2012, High Performance HMI (`references/high-performance-hmi.md`) | Grey when normal, colour only for abnormal; analog/trend with normal and alarm bands instead of bare numbers; display hierarchy; redundant alarm coding |
| Wickens 2008, multiple resources (`references/wickens-multiple-resources.md`) | Pit crew share attention between radio (auditory-verbal) and screen (visual-spatial): favour spatial/analog encodings, short text, few traces |
| FAA HF-STD-001B (`references/faa-hf-std-001b.md`) | Concrete rules: reserved colour meanings, at most 4 colours per screen, labelled axes with units, no more than 1 alphanumeric update per second, flashing only for urgent alarms |

## Step 0: ask the people who will use it (always, before designing)

The users know things no DBC or firmware file says: who is watching, during what, which
decisions they make, what "wrong" looks like, and what they are doing with their other hand.
Endsley's goal-directed task analysis and Hollifield's steps 3-4 (performance goals, task analysis)
both start here, and Wickens' point about concurrent tasks (radio, driving, debugging) can only
come from them. So **interview first**, and keep asking at the checkpoints below.

How to ask:
- Use the AskUserQuestion tool when it is available; otherwise ask in plain text.
- **Short rounds:** at most 4 questions per round, each with 2-4 concrete options and your
  recommended default marked, so answering takes seconds. Free text is always allowed.
- Ask only what changes the design. Skip anything the code, DBC, firmware or an earlier
  answer already settles, and say what you assumed instead.
- If the user says "just use defaults", proceed, but list every assumption in your summary.

Round 1, context (before any layout): who reads it and when; the situation (race, bench test,
debugging, demo); the decisions they make from it; what they are doing at the same time.
Round 2, what matters (after reading the DBC/firmware, before generating): which signals are
critical vs nice to have; what "abnormal" means where firmware has no limit; what must be
noticed out of the corner of the eye; screen/viewing conditions; **how dense it should be**
(method step 4: this follows from who reads it, from how far, and what else they are doing).
Checkpoints (during and after): **confirm every threshold that is your judgement rather than
firmware** (say which is which); show a screenshot and ask what is hard to read or easy to miss;
when a request is ambiguous (e.g. "make it stand out", "this looks stupid"), offer 2-3 concrete
alternatives with previews instead of guessing.

Question bank with UBC Solar defaults: `references/interview-questions.md`. Record the answers
(who, situation, decisions, thresholds and their source) in the PR or design notes, so the next
person knows why the display looks the way it does.

## Method

1. **Task analysis first**, built from the step-0 answers. For each board/view, write down who reads it and their goals.
   For each goal list the L1 elements (what to perceive), L2 (what they mean: in band?
   reset? stuck?) and L3 (where they are heading: trend toward a limit). Only signals that
   serve a goal go on the top half of the screen.
2. **Get the facts from the source of truth.** Signal names, units, scaling and fault
   limits come from the DBC and firmware, not from the old dashboard. If a panel needs a
   signal the DBC lacks, check the firmware (`firmware_v4/firmware/components/<board>/`):
   firmware sends it → fix the DBC; firmware doesn't → fix or drop the panel. Write the
   evidence (file:line) into the PR.
3. **Use the standard board skeleton** (all boards identical, so readers know where to look):
   - **Fault banner (very top, full width, `Board.fault_banner`):** blank when all is normal.
     Solid red "ACTIVE FAULT: <bits>" while a firmware fault bit is set; solid orange
     "WARNING: <conditions>" when something is wrong that isn't a fault bit: link lost, board
     rebooted < 60 s ago, a sensor not reading, no GPS satellites/fix, a value in its caution
     band, a cyclic-data timeout. Both at once: red, faults then warnings. Full width so it is
     caught in peripheral vision. Cleared faults are not on the banner (yellow CLEARED on the
     strip). Warning checks are `{"cls","field","when","text","show","unit"}` dicts.
   - Flux gotcha: a `map()` that returns a fresh record built only from constants yields no
     rows; use `{r with _value: ...}` then `keep()`. `union()` needs two or more streams, and
     `findColumn()` reads only the first table, so `group()` before it.
   - **Row 1, Health & faults:** link freshness (s since last frame, red when stale),
     uptime (reset detector), MCU Vdd / temperature with the firmware fault limit as the
     red threshold, the board's key state, and **one fault strip** (state timeline, OK grey /
     FAULT red, `max` per window so a single faulted frame is never averaged away).
     Each row is OK (grey) until that signal faults, FAULT (red) while it is set, then CLEARED
     (yellow) for the rest of the time range shown, so a past fault stays visible on its own row.
     (A separate status tile next to the strip was tried and looked heavy and redundant.)
   - **Rows 2+, grouped data:** one row per goal (e.g. GPS position & status, motion, IMU).
     Trends with the alarm band drawn in, at most 4 traces each; enums and bits as state
     timelines with a word for every state.
   - **Last, raw/diagnostic:** collapsed row for things you only need when diagnosing.
4. **Pick the density the reader needs, then build to it.** Density is a design decision
   made from the step-0 answers, not a house style. Decide it per display, say which you
   chose and why, and change it when the answers change (ask if they don't settle it).

   | Go **dense** (`Dash(density="dense")`) when | Stay **roomy** (the default) when |
   |---|---|
   | One reader is responsible for many signals or several boards | The display covers one board or one question |
   | It is read close up: laptop or desk monitor | It is read from across the pit tent, in daylight, or on a phone |
   | The reader's main job is watching this screen | They glance at it while on the radio, driving or debugging |
   | They know the system and want everything in one place | They are new to it, or it is a demo |
   | Scrolling would hide something they must not miss | The whole display already fits one screen |

   Dense is what the team liked in a hand-built dashboard: a full first screen. Roomy is
   what the four Cascadia board dashboards use. A mixed answer is normal: a dense overview on
   top of roomy board dashboards, or a dense health band above roomy trends. The driver LCD
   is always roomy. Whichever you pick, **"is anything wrong?" must be answered in the top 22
   grid rows** (one 1080p screen), because a glance does not scroll.

   Dense means more information per screen, **not more panels**. The first dense overview
   (31 small tiles for four boards) failed its first reader: "I cannot parse this at all".
   What went wrong, and the limits that follow:
   - **At most 12 panels per named section.** Thirty boxes of equal weight give the eye
     nowhere to start. A hand-built team dashboard with 37 panels reads well, because
     row headers split it into sections of 3 to 12. Get density by putting more into one
     panel and by naming sections, not by adding panels.
   - **Same question for many things: one table or one timeline, not a tile each.** Four
     boards x (link, uptime, state, faults) is a 4-row table, not 16 tiles. Rows and columns
     are read far faster than a grid of boxes, and the row is the grouping.
   - **Groups must be visible.** A "TEL:" prefix in a small title does not separate boards.
     Use a table row, a row header, or one panel per group.
   - **One line per problem, never a sentence of them.** A banner that joins ten conditions
     from four boards with commas is a wall of text. Per-board lines (a table) scale; the
     banner stays for a single board.
   - **Colour budget.** If more than a few cells can be red at once, nothing stands out.
     One coloured status cell per row; the detail next to it stays plain text.
   Techniques that do work:
   - **Small tiles with fixed text sizes** for a few current values: 3 columns x 3 rows. A
     dense `Dash` sizes stats that way and fixes their text sizes (`compact()`). Never
     narrower than 3 columns: at 2 the panel title truncates to "TEL:...". Keep titles to
     about 20 characters at 3 columns.
   - **Mini trends.** A single-trace trend with `legend=False`: the title names the trace,
     and the alarm band still shows where it is heading.
   - **Side by side, not stacked.** Put a state and its history, or a value and its trend,
     next to each other. Use `below=True` to stack two short panels beside a tall one.
   - **No empty cells on a one-screen display.** Widths in a band add to 24.
   - **Still one thing per panel.** No more than 4 traces, no numbers without units, no
     panels that need their description to be read.
   **Show a screenshot before calling it done**, and if the reader hesitates, offer two or
   three concrete layouts with previews (step 0 checkpoints). A readable roomy display beats
   a dense one nobody can read.
   **Pick the device too** (`Dash(device=...)`): `laptop` (default), `ipad` or `phone`. Device is
   separate from density: it sets what fits, density sets how much the reader wants.
   - **phone** (checking, one hand): Grafana 9.5 stacks every panel full width below 769 px and
     ignores x and w, so build one column in reading order: status or fault banner first, then a
     few large tiles, the fault strip, one trend. Status tables use `hide=("Link", "Uptime")` and
     `narrow=True`; table cells do not wrap, so "What is wrong" is what gets cut. 14 rows show.
   - **ipad** (troubleshooting, landscape): the grid is kept but a column is about 49 px, so stats
     need 4 columns. Put the fault strip and the trend that explains it side by side; 16 rows show.
   - Phone and iPad have no boards links bar (it eats the top of the screen); the pit status
     table opens each board, and each board page has one "← Pit" button (`Dash.link_to()`).
   - The device is added as a tag, so the linter checks that screen's fold. Reference: `examples/sunlink_cascadia_mobile.py` (pit crew, 2026-12-08).
   - The **driver LCD** is not Grafana; it is not a `device` here yet.
5. **What makes a display parse** (learned from reviewing a hand-built dashboard its readers
   liked against the overview they could not read). Apply all of these:
   - **Named sections, most important first.** Row headers in the reader's words (Health,
     GPS, Motor temperature, Driver inputs). A section answers one question.
   - **Size by importance.** The thing looked at most gets the most room; a link age or an
     uptime gets a small tile. Equal-sized panels say "all equally important".
   - **Limits in the title and on the trend.** `trend(limits=...)` writes them into the
     title ("MDI: Motor temperature (°C) | caution 95 · max 100") and draws the band. On
     tiles use `with_limits()` when the title stays under about 26 characters at 4 columns.
   - **Scale the axis to the limits, not to the data.** Set `vmin`/`vmax` a little outside
     the limits: the limit lines stay on screen and sensor noise stays flat. On auto-scale,
     1 °C of noise on a 60 °C motor reading fills the panel and the limits are nowhere to be seen.
   - **Name the culprit.** For many identical units show lowest, highest, average and spread
     with the unit's name ("Lowest · unit 7"): `extremes()`. Nobody should hunt through 32 bars.
   - **Many identical units on one chart.** All units side by side as `bars()`,
     so the odd one out is obvious. Bars are grey and change colour only past a limit.
   - **A state next to its history.** The current state as a word, its timeline beside or
     under it, so a restart or a fault is visible after it happened.
   - **Missing data must not look normal.** Tiles read "NO DATA". A sensor at its floor
     value (a temperature sensor reading -30.0 °C in a warm pit) is a warning, not a cool reading.
   - **Every fault bit of every board, and a check that the display agrees with itself.**
     A reviewed dashboard had no panel for one board's fault bits, and showed "all OK" in green
     next to a value past its limit. List the DBC's fault bits and tick them off; when a
     value is past a limit and its flag is clear, say so in the review.
6. **Overview first (high-performance HMI display hierarchy).** When a reader is responsible for several
   boards, build a level-1 overview and keep the board dashboards as level 2. The overview
   is `status_table()`: one row per board with Status (OK / WARNING / FAULT / LINK LOST /
   NO DATA, the only coloured cell), what is wrong in words, link age and uptime. Under it,
   the two or three trends whose direction matters most. That is four or five panels in
   total. The table takes the same fault bits, warnings and limits as the board dashboards
   (share the constants, as `examples/sunlink_cascadia.py` does), and a click on a board
   name opens its dashboard. Nothing appears only on the overview. For Cascadia the overview is
   the phone/iPad pit screen; the laptop overview (`PROD_PAS_Cascadia.json`) was dropped on
   2026-12-08, so laptop readers go straight to the board dashboards.
7. **Colour discipline.** Grey = normal/OK/off. Blue = active/advisory (an input is on, a
   less common mode). Orange = caution/marginal/timeout/unknown. Red = fault/out of limit.
   Never red or green as the only cue; every coloured state also has text. Colour never
   means identity: six normal values in six hues make an orange one look like a caution. No decorative
   colour, 3D or animation. Values outside an enum table read "UNKNOWN" in orange.
   Alarm red is saturated (#ff1a1a) so it reads as an alarm, not decoration. Stat tiles fill
   with colour only when abnormal (normal and advisory states stay unfilled), so a red tile is
   the only filled thing on the row.
8. **Every numeric panel has a unit** (Grafana unit id or `suffix: <unit>`), and every panel
   title is `<BOARD>: <Signal> (<unit>)` per sunlink `docs/GRAFANA.md`. Dashboard titles are
   `<BUCKETS>: <TITLE> - <CAR>` with a fixed uid. Put the meaning and the source of each
   threshold in the panel description (knowledge in the display, not in someone's head).
9. **Verify, then look.** Lint against the DBC, prove every panel returns rows, then
   screenshot and review against this checklist. Random data proves queries and layout,
   not values; say so, and recheck on live or logged data when it's available.

## Tools (in this skill's `scripts/`)

| Script | Use |
|---|---|
| `hmi_grafana.py` | Library: `Board` (queries, freshness, uptime, faults), `Dash` (flow layout, rows, `below=True` / `beside=True` stacking, `density="roomy"` or `"dense"` default panel sizes), `stat`, `trend` (alarm bands and limits in the title, `legend=False`), `bars` and `extremes` (many identical units; `units_flux` feeds both), `with_limits` / `limit_steps` (one limits dict for title, band and tile colour), `divide` (mV to V), `timeline` (state words, per-group mappings), `geomap` (OSM basemap, works offline from the CARTO key), `status_table` (level-1 overview: a row per board), `compact` (fixed text sizes for small tiles). Grafana 9.5 / schemaVersion 38 |
| `check_dashboard.py --dbc car.dbc *.json` | Every `_field` / `class` exists for that board in the DBC; numeric panels have units; naming; trace count; more than 12 panels or empty cells on the first screen; stats too narrow for their title. Exit 1 on errors. Run it on old dashboards too: it lists exactly which panels are stale |
| `check_panels_live.py *.json` | Runs every panel query through Grafana (`GRAFANA_URL`, `GRAFANA_AUTH`) and lists panels with no rows. `--influx --show` runs them straight on InfluxDB (`INFLUX_URL`, `INFLUX_ORG`, `INFLUX_TOKEN_FILE`) and prints the rows, for when you only have a read token to someone else's database |

`examples/sunlink_cascadia.py` builds the four Cascadia board dashboards (TEL, MDI, DRD,
STR) and is the reference for new boards: `python examples/sunlink_cascadia.py <sunlink>/dashboards/PROD`.
`examples/sunlink_cascadia_mobile.py` builds the phone and iPad pit screens (a pit status table
and one page per board, from one spec per board; the reference for overviews) into `PROD_PHONE/` and `PROD_iPad/`:
`python examples/sunlink_cascadia_mobile.py <sunlink>/dashboards`.
`tests/` covers the device setting, the density setting, the status table and the linter's density checks: `pytest tests`.

## Sunlink specifics and gotchas

- InfluxDB layout: bucket `CAN_prod`, `_measurement` = DBC sender, `_field` = signal,
  tag `class` = message name. Filter on all three so same-named signals can't collide.
- Grafana 9.5 state timeline: colour mode must be `fixed`, not `thresholds`, or it merges
  states into threshold ranges ("-∞+") and ignores value mappings.
- Flux frames name series by `_field` once you `keep(["_time","_value","_field"])`; don't
  set `displayName` to `${__field.labels._field}` (it renders literally).
- Grafana 9.5 does not wrap the values of one stat into a grid: many values in one stat
  end up in a single row or column. Use a table instead.
- A table built with `array.from()` needs every row to have the same column types. For a
  missing number use `debug.null(type: "float")` (`import "internal/debug"`), which Grafana
  shows as an empty cell.
- A frame without a `_time` column names its series "_value <field>", which also breaks
  `byName` overrides. Keep `_time` (or add `_time: now()`) in every query.
- A stat's `noValue` also replaces an empty string, so a banner that is blank when all is
  well needs `noValue: " "`.
- The flow layout leaves a hole beside a tall panel (a map). Fill it with `below=True` then
  `beside=True`.
- Two groups on one state timeline from the same message can drop a row; if a row is
  missing, give it its own panel.
- Local test stack: `docker compose -p <name> up -d --no-deps influxdb grafana` with an
  untracked override that sets `DOCKER_INFLUXDB_INIT_MODE=setup` and the admin token, then
  `./link_telemetry.py -r can --prod -f 200 --force-random --batch-size 400 --local --dbc ./dbc/<car>.dbc`.
  Check that the parser really uses that DBC: the `--dbc` override only took effect for the
  random generator and decoder after they were changed to read `parameters.CAR_DBC` at
  call time, and enum (VAL_) signals need `decode_choices=False` or InfluxDB rejects the write.

## Review checklist

- [ ] Users interviewed (step 0); judgement thresholds confirmed with them, sources noted
- [ ] Health and faults row on top, same layout as the other boards
- [ ] Density chosen from the step-0 answers (dense or roomy) and the reason written down
- [ ] First 22 grid rows answer "is anything wrong?" without scrolling; when dense, no empty cells
- [ ] No stat narrower than 3 columns; nothing truncated in the screenshot
- [ ] Named sections, at most 12 panels each; same-shaped values share a table or timeline
- [ ] Limits in trend titles and on the trend; axis scaled so the limits are on screen
- [ ] Many identical units: bars plus named lowest/highest; missing data reads NO DATA
- [ ] Several boards for one reader: a level-1 status table exists and links to each board
- [ ] The reader has seen a screenshot and could say what is wrong within a few seconds
- [ ] Every fault/flag bit in the DBC for this board is on the fault strip
- [ ] Thresholds match firmware limits (cited in the description)
- [ ] Units on every numeric panel; axis ranges sensible (min 0 where physical)
- [ ] Colour only for abnormal (plus blue for active inputs), always with text
- [ ] ≤ 4 traces per trend; trends for anything whose direction matters
- [ ] `check_dashboard.py` 0 errors; `check_panels_live.py` 0 empty
- [ ] Screenshot reviewed; differences from live data noted
