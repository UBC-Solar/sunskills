"""Dense overview helpers: run with `pytest` from the skill folder. No Grafana or InfluxDB needed."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "examples"))

import check_dashboard  # noqa: E402
import check_panels_live  # noqa: E402
import hmi_grafana as hg  # noqa: E402


def test_compact_sets_text_sizes_and_rejects_non_stat():
    p = hg.compact(hg.stat("TEL: X", "q", "none"))
    assert p["options"]["text"] == {"titleSize": hg.COMPACT_TITLE_PX, "valueSize": hg.COMPACT_VALUE_PX}
    with pytest.raises(ValueError):
        hg.compact(hg.trend("TEL: X", "q", "none"))


def test_trend_legend_can_be_hidden():
    assert hg.trend("TEL: X", "q", "none")["options"]["legend"]["showLegend"] is True
    assert hg.trend("TEL: X", "q", "none", legend=False)["options"]["legend"]["showLegend"] is False


def test_status_table_has_one_row_per_board_and_colours_only_status():
    p = hg.status_table("Car: Board status", [
        {"board": hg.Board("TEL"), "uid": "car-tel", "cls": "TELDiagnostics", "fields": ["IMUReadFail"],
         "heartbeat": "TELTimeSinceBootup", "labels": {"IMUReadFail": "IMU read failed"},
         "warnings": [{"cls": "CANBusLoad", "field": "BusLoad", "when": "r._value >= 70", "text": "CAN bus load"}]},
        {"board": hg.Board("STR"), "uid": "car-str", "cls": "STRFlags", "fields": ["STRMCUOverTemp"],
         "heartbeat": "STRTimeSinceBootup"},
    ])
    q = p["targets"][0]["query"]
    assert 'Board: "TEL", Status: s0' in q and 'Board: "STR", Status: s1' in q
    assert '{key: "IMUReadFail", value: "IMU read failed"}' in q
    assert 'w1 = ""' in q                                     # no warnings configured for STR
    coloured = [o["matcher"]["options"] for o in p["fieldConfig"]["overrides"]
                if any(pr["id"] == "custom.cellOptions" for pr in o["properties"])]
    assert coloured == ["Status"]
    words = next(pr["value"] for o in p["fieldConfig"]["overrides"] for pr in o["properties"]
                 if pr["id"] == "mappings")[0]["options"]
    assert words["OK"]["color"] == hg.TRANSPARENT and words["FAULT"]["color"] == hg.RED


def test_dash_density_sets_default_sizes_and_compacts_stats():
    roomy, dense = hg.Dash("PROD: X - Car", "x"), hg.Dash("PROD: X - Car", "x", density="dense")
    r = roomy.add(hg.stat("TEL: X", "q", "none"))
    d = dense.add(hg.stat("TEL: X", "q", "none"))
    assert (r["gridPos"]["w"], r["gridPos"]["h"]) == hg.DENSITY["roomy"]["stat"] and "text" not in r["options"]
    assert (d["gridPos"]["w"], d["gridPos"]["h"]) == hg.DENSITY["dense"]["stat"]
    assert d["options"]["text"]["valueSize"] == hg.COMPACT_VALUE_PX
    t = dense.add(hg.trend("TEL: Y", "q", "none"))
    assert (t["gridPos"]["w"], t["gridPos"]["h"]) == hg.DENSITY["dense"]["*"]


def test_dash_keeps_caller_text_sizes_and_rejects_bad_input():
    dense = hg.Dash("PROD: X - Car", "x", density="dense")
    p = dense.add(hg.compact(hg.stat("TEL: X", "q", "none"), value_px=18))
    assert p["options"]["text"]["valueSize"] == 18
    with pytest.raises(ValueError):
        dense.add(hg.stat("TEL: X", "q", "none"), w=2)        # title would truncate
    with pytest.raises(ValueError):
        hg.Dash("PROD: X - Car", "x", density="packed")


def test_empty_cells_above_fold():
    full = [{"gridPos": {"x": 0, "y": 0, "w": 24, "h": 2}}, {"gridPos": {"x": 0, "y": 2, "w": 24, "h": 40}}]
    assert check_dashboard.empty_cells_above_fold(full) == 0
    gap = [{"gridPos": {"x": 0, "y": 0, "w": 20, "h": 3}}]
    assert check_dashboard.empty_cells_above_fold(gap) == 4 * 3


def test_pit_screens_are_few_panels_and_the_ipad_one_has_no_holes():
    import sunlink_cascadia_mobile as mobile
    for device in mobile.DEVICE_DIRS:
        panels = mobile.pit_dash(device).json()["panels"]
        assert len(panels) <= check_dashboard.OVERVIEW_MAX_PANELS
    ipad = mobile.pit_dash("ipad").json()["panels"]
    assert check_dashboard.empty_cells_above_fold(ipad, check_dashboard.FOLD_ROWS_BY_DEVICE["ipad"]) == 0


def _tiles(n: int, y0: int) -> list[dict]:
    return [{"type": "stat", "title": f"TEL: T{i}", "gridPos": {"x": 3 * (i % 8), "y": y0 + 3 * (i // 8), "w": 3, "h": 3},
             "options": {"text": {}}, "fieldConfig": {"defaults": {"unit": "none"}}} for i in range(n)]


def _warnings(tmp_path, panels: list[dict]) -> list[str]:
    path = tmp_path / "d.json"
    path.write_text(json.dumps({"uid": "x", "title": "PROD: X - Car", "panels": panels}))
    _, _, errs, warns = check_dashboard.check(path, {}, {}, {})
    assert not errs
    return warns


def test_panel_budget_is_per_section(tmp_path):
    crowded = _warnings(tmp_path, _tiles(24, 0))
    assert any("24 panels in section 'top'" in w for w in crowded)
    row = {"type": "row", "title": "More", "gridPos": {"x": 0, "y": 6, "w": 24, "h": 1}, "panels": []}
    sectioned = _warnings(tmp_path, _tiles(12, 0) + [row] + _tiles(12, 7))
    assert not any("panels in section" in w for w in sectioned)


def test_limit_lines_are_not_counted_as_traces(tmp_path):
    line = {"refId": "B", "query": 'import "array"\narray.from(rows: [{_value: 4.2}])'}
    data = {"refId": "A", "query": 'from(bucket: "b") |> filter(fn: (r) => r["_field"] == "a" or r["_field"] == "b")'}
    panel = {"type": "timeseries", "title": "MPPT: String voltages", "gridPos": {"x": 0, "y": 0, "w": 24, "h": 8},
             "fieldConfig": {"defaults": {"unit": "volt"}}, "targets": [data, line, line, line]}
    assert not any("traces" in w for w in _warnings(tmp_path, [panel]))


def test_limits_go_into_titles_and_thresholds():
    limits = {"low": 2.75, "caution_low": 2.85, "caution_high": 4.1, "high": 4.2}
    assert hg.with_limits("MPPT: String (V)", limits) == "MPPT: String (V) | min 2.75 · caution below 2.85 · caution 4.1 · max 4.2"
    assert [s["color"] for s in hg.limit_steps(limits)["steps"]] == [hg.RED, hg.ORANGE, hg.GREY, hg.ORANGE, hg.RED]
    assert hg.trend("MDI: T (°C)", "q", "celsius", limits={"high": 100})["title"] == "MDI: T (°C) | max 100"
    assert hg.with_limits("X", None) == "X"


def test_dash_beside_fills_the_space_next_to_a_tall_panel():
    d = hg.Dash("PROD: X - Car", "x")
    d.add(hg.trend("TEL: Map", "q", "none"), w=12, h=14)
    d.add(hg.trend("TEL: A", "q", "none"), w=12, h=6)
    lower = d.add(hg.trend("TEL: B", "q", "none"), w=6, h=8, below=True)
    right = d.add(hg.trend("TEL: C", "q", "none"), w=6, h=8, beside=True)
    assert lower["gridPos"] == {"x": 12, "y": 6, "w": 6, "h": 8}
    assert right["gridPos"] == {"x": 18, "y": 6, "w": 6, "h": 8}
    assert check_dashboard.empty_cells_above_fold(d.json()["panels"]) == 0


def test_banner_stays_blank_and_tiles_say_no_data():
    assert hg.Board("TEL").fault_banner("TELDiagnostics", ["IMUReadFail"])["fieldConfig"]["defaults"]["noValue"] == " "
    assert hg.stat("TEL: X", "q", "none")["fieldConfig"]["defaults"]["noValue"] == "NO DATA"


def test_grafana_vars_go_after_imports():
    q = check_panels_live.with_grafana_vars('import "array"\nfrom(bucket: "b")', "now-5m", "now")
    assert q.split("\n")[1] == "option v = {timeRangeStart: -5m, timeRangeStop: now(), windowPeriod: 1s}"
    with pytest.raises(ValueError):
        check_panels_live.with_grafana_vars('x = 1\nimport "array"', "now-5m", "now")


def test_units_keep_time_so_series_are_named_by_unit():
    flux = hg.units_flux("MPPT", "^MPPTInput", "String", "Voltage", divide=1000.0)
    assert 'keep(columns: ["_time", "_value", "_field"])' in flux
    spread = hg.extremes("MPPT: String (V)", flux, "volt", {"low": 2.75}, {"caution_high": 0.03, "high": 0.08})
    override = spread["fieldConfig"]["overrides"][0]
    assert override["matcher"]["options"] == "Spread"
    assert [s["color"] for s in override["properties"][0]["value"]["steps"]] == [hg.TRANSPARENT, hg.ORANGE, hg.RED]
    assert "_time: now()" in spread["targets"][0]["query"]


# ----------------------------------------------------------------------------- devices
def test_phone_stacks_every_panel_full_width_in_reading_order():
    d = hg.Dash("PROD: X Phone - Car", "x", ["car"], device="phone")
    a = d.add(hg.stat("TEL: A", "q", "none"), w=4)
    b = d.add(hg.trend("TEL: B", "q", "none"), w=12, h=6, beside=True)
    assert a["gridPos"] == {"x": 0, "y": 0, "w": 24, "h": 4}
    assert b["gridPos"] == {"x": 0, "y": 4, "w": 24, "h": 6}
    assert "phone" in d.json()["tags"]


def test_device_sets_tile_width_floor_and_rejects_unknown():
    with pytest.raises(ValueError):
        hg.Dash("PROD: X - Car", "x", device="ipad").add(hg.stat("TEL: X", "q", "none"), w=3)
    with pytest.raises(ValueError):
        hg.Dash("PROD: X - Car", "x", device="watch")
    assert "ipad" in hg.Dash("PROD: X - Car", "x", device="ipad").json()["tags"]
    assert hg.Dash("PROD: X - Car", "x").json()["tags"] == []        # laptop stays as it was


def test_status_table_can_hide_columns_for_narrow_screens():
    entry = {"board": hg.Board("STR"), "uid": "u", "cls": "STRFlags", "fields": ["STRMCUOverTemp"],
             "heartbeat": "STRTimeSinceBootup"}
    p = hg.status_table("Car: Board status", [entry], hide=("Link", "Uptime"))
    assert p["transformations"] == [{"id": "organize", "options": {"excludeByName": {"Link": True, "Uptime": True}}}]
    assert "transformations" not in hg.status_table("Car: Board status", [entry])
    widths = {o["matcher"]["options"]: pr["value"] for o in hg.status_table("C: S", [entry], narrow=True)
              ["fieldConfig"]["overrides"] for pr in o["properties"] if pr["id"] == "custom.width"}
    assert (widths["Board"], widths["Status"]) == hg.STATUS_W["narrow"]
    assert [hg.status_table_h(n) for n in (3, 4, 7)] == [7, 8, 12]      # sizes checked on screenshots


def test_linter_uses_the_device_fold_and_wants_full_width_on_phone(tmp_path):
    half = {"type": "text", "title": "TEL: A", "gridPos": {"x": 0, "y": 0, "w": 12, "h": 20}}
    path = tmp_path / "p.json"
    path.write_text(json.dumps({"uid": "x", "title": "PROD: X - Car", "tags": ["phone"], "panels": [half]}))
    _, _, _, warns = check_dashboard.check(path, {}, {}, {})
    assert any("full width" in w for w in warns)
    assert any(f"top {check_dashboard.FOLD_ROWS_BY_DEVICE['phone']} rows" in w for w in warns)
    path.write_text(json.dumps({"uid": "x", "title": "PROD: X - Car", "tags": ["ipad"], "panels": [half]}))
    _, _, _, warns = check_dashboard.check(path, {}, {}, {})
    assert any(f"top {check_dashboard.FOLD_ROWS_BY_DEVICE['ipad']} rows" in w for w in warns)


def test_mobile_example_matches_laptop_faults_and_fits_each_screen():
    import sunlink_cascadia as laptop
    import sunlink_cascadia_mobile as mobile
    dashes = mobile.build_all()
    assert {d.device for d in dashes} == {"phone", "ipad"}
    assert all("Ipad" not in d.json()["title"] for d in dashes)
    assert any(d.json()["title"] == "PROD: Pit iPad - Cascadia" for d in dashes)
    for d in dashes:
        j = d.json()
        panels = j["panels"]
        queries = " ".join(t["query"] for p in panels for t in p.get("targets", []))
        if d.device == "phone":
            assert all(p["gridPos"]["w"] == 24 for p in panels), j["title"]
        else:
            assert check_dashboard.empty_cells_above_fold(panels, check_dashboard.FOLD_ROWS_BY_DEVICE["ipad"]) == 0, \
                j["title"]
        for board, (_, bits) in laptop.FAULTS.items():
            if j["uid"].endswith(board.lower()):
                assert all(f'"{bit}"' in queries for bit in bits), (j["title"], board)
                assert panels[0]["title"] == f"{board}: Fault banner"      # first thing on every board page
    pit = {d.device: d.json() for d in dashes if d.json()["uid"].endswith("-pit")}
    for device, j in pit.items():
        q = j["panels"][0]["targets"][0]["query"]
        assert all(f'uid: "cascadia-{device}-{b.lower()}"' in q for b in mobile.BOARDS)   # links stay on the device


def test_only_laptop_keeps_the_boards_links_bar():
    # On a phone or iPad the pit status table is the navigation, and one button leads back to it.
    assert hg.Dash("PROD: X - Car", "x", ["car"], device="phone").json()["links"] == []
    assert hg.Dash("PROD: X - Car", "x", ["car"], device="ipad").json()["links"] == []
    assert hg.Dash("PROD: X - Car", "x", ["car"]).json()["links"]


def test_mobile_board_pages_get_one_button_back_to_the_pit():
    d = hg.Dash("PROD: X - Car", "x", ["car"], device="phone")
    d.link_to("← Pit", "car-phone-pit")
    assert d.json()["links"] == [{"title": "← Pit", "type": "link", "url": "/d/car-phone-pit",
                                  "keepTime": True, "asDropdown": False, "includeVars": False,
                                  "targetBlank": False, "icon": "dashboard", "tags": [], "tooltip": ""}]
    import sunlink_cascadia_mobile as mobile
    for dash in mobile.build_all():
        j = dash.json()
        want = [] if j["uid"].endswith("-pit") else [f"/d/cascadia-{dash.device}-pit"]
        assert [link["url"] for link in j["links"]] == want, j["title"]
