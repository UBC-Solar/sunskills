#!/usr/bin/env python3
"""
Worked example: Cascadia pit screens for a phone and an iPad.

    python sunlink_cascadia_mobile.py <sunlink>/dashboards

writes PROD_PHONE/ and PROD_iPad/ (one pit screen and one page per board for each device).

Who and when (step 0, Christopher Lam, 2026-12-08): the pit crew, walking round the car with a
phone or an iPad, going through checks or quickly troubleshooting. So:
  phone  checking: one hand, one glance. The pit screen is the status table (a row per board);
         tapping a board opens its page: fault banner, a few values, fault strip, one trend.
  iPad   troubleshooting: held closer, landscape. The same page laid out in two columns so the
         fault strip and the trend that explains it are side by side on one screen.

Every fault bit, warning and limit comes from the laptop example (sunlink_cascadia.py), so a
phone can never say OK while the laptop says FAULT.
One spec per board (PAGES) feeds both layouts, so the two devices show the same things.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from hmi_grafana import (  # noqa: E402
    GREY,
    ORANGE,
    RED,
    Board,
    Dash,
    compact,
    stat,
    status_table,
    status_table_h,
    steps,
    timeline,
    trend,
    value_map,
    with_limits,
)
from sunlink_cascadia import (  # noqa: E402
    CAR,
    DRIVE_STATE,
    FAULT_LABELS,
    FAULTS,
    GPS_FIX,
    HEARTBEAT,
    MCU,
    MOTOR_CAUTION_C,
    MOTOR_FAULT_C,
    OFF_ON,
    TAGS,
    WARNINGS,
)

BOARDS = ["TEL", "MDI", "DRD", "STR"]
DEVICE_DIRS = {"phone": "PROD_PHONE", "ipad": "PROD_iPad"}
DEVICE_NAMES = {"phone": "Phone", "ipad": "iPad"}   # how the device is written in titles
# Text sizes (px). A phone tile is full width, so Grafana's auto size would make the value huge
# and the title tiny; an iPad tile is 6 of 24 columns (about 290 px).
TILE_PX = {"phone": (12, 24), "ipad": (13, 26)}   # phone was (14, 32): too big on a real iPhone (2026-12-08)
TILE_H = 3                 # grid rows per tile on an iPad
# Phone (2026-12-08, "be efficient with the space"): a 24 px value fits under the header in 2 rows,
# strips need one row per bit plus one for the time axis, and trends read fine at 5.
PHONE_TILE_H = 2
STRIP_AXIS_H = 1
# Phone fault banner: at the laptop's 28 px, "ACTIVE FAULT: ..." ran off both edges of a 390 px
# screen (screenshot 2026-12-08); 18 px still read too big on a real iPhone, so 15 px.
PHONE_BANNER_PX = 15
PHONE_BANNER_H = 3
TREND_H = {"phone": 5, "ipad": 8}
IPAD_FOLD = 16             # check_dashboard.FOLD_ROWS_BY_DEVICE["ipad"]
IPAD_HALF = 12             # columns: strips on the left, the explaining trend on the right
MIN_STRIP_H = 4            # grid rows below which a fault strip's rows are too thin to read
PIT_SIDE_W = 10            # iPad pit: status table 14 columns, live values 10


def uid(device: str, page: str) -> str:
    return f"cascadia-{device}-{page.lower()}"


def tile(panel: dict, device: str) -> dict:
    title_px, value_px = TILE_PX[device]
    return compact(panel, value_px=value_px, title_px=title_px)


# ----------------------------------------------------------------------------- per-board specs
# Each returns {"head": (panel, h), "tiles": [stat], "strips": [(panel, phone h)], "trends": [trend]}.
# Fresh panels on every call: Dash.add() writes positions into them.

def board_head(name: str) -> tuple[dict, int]:
    b = Board(name)
    return b.fault_banner(*FAULTS[name], heartbeat=HEARTBEAT[name][0], warnings=WARNINGS[name]), 3


def link_tiles(name: str) -> list[dict]:
    b = Board(name)
    return [b.freshness(HEARTBEAT[name][0], title=b.t("Link", "s")), b.uptime(*HEARTBEAT[name])]


def fault_strip(name: str) -> tuple[dict, int]:
    cls, bits = FAULTS[name]
    strip = Board(name).faults(cls, bits, description=f"{cls} bits, same as the laptop dashboard.")
    return strip, STRIP_AXIS_H + len(bits)


def tel_page() -> dict:
    b = Board("TEL")
    return {"head": board_head("TEL"), "strips": [fault_strip("TEL")], "tiles": link_tiles("TEL") + [
        stat(b.t("GPS fix"), b.q("TELGpsStatus", "GpsFixType", "last"), "none", mappings=value_map(GPS_FIX),
             sparkline=False, description="Only 3D fix is normal."),
        stat(b.t("Bus load", "%"), b.q("CANBusLoad", "BusLoad"), "percent",
             steps((None, GREY), (70, ORANGE), (90, RED)), decimals=0, description="Orange 70 %, red 90 %.")],
        "trends": [trend(b.t("GPS satellites", "count"), b.q("TELGpsStatus", ["GpsSatsUsed", "GpsSatsHeard"], "last"),
                         "suffix: sats", vmin=0, limits={"low": 4},
                         description="Fewer than 4 used cannot give a 3D fix.")]}


def mdi_page() -> dict:
    b = Board("MDI")
    temp = b.q("MDIMotorTemperature", "MotorTemperature")
    return {"head": board_head("MDI"), "strips": [fault_strip("MDI")], "tiles": link_tiles("MDI") + [
        stat(with_limits(b.t("Motor temp", "°C"), {"high": MOTOR_FAULT_C}), temp, "celsius",
             steps((None, GREY), (MOTOR_CAUTION_C, ORANGE), (MOTOR_FAULT_C, RED)), decimals=0,
             description="Orange from 95 °C, red at 100 °C (MDIMotorOverTemp)."),
        stat(b.t("RTD read"), b.q("MDIMotorTemperature", "RTDReadSuccess", "min"), "none",
             mappings=value_map({0: ("FAILED", RED), 1: ("OK", GREY)}), sparkline=False,
             description="FAILED: the motor temperature is not valid.")],
        "trends": [trend(b.t("Motor temperature", "°C"), temp, "celsius", decimals=0, vmin=0, legend=False,
                         limits={"caution_high": MOTOR_CAUTION_C, "high": MOTOR_FAULT_C},
                         description="Watch the slope to see the limit coming.")]}


def drd_page() -> dict:
    b = Board("DRD")
    timeouts = timeline(b.t("Data timeouts"), b.q("DRDDiagnostics", [
        "SpeedTimeout", "DriveStateTimeout", "SOCTimeout", "VoltageTimeout", "CurrentTimeout", "AccelTimeout"], "max"),
        {0: ("OK", GREY), 1: ("TIMEOUT", ORANGE)}, description="An input the LCD shows stopped arriving.")
    strips = [fault_strip("DRD"), (timeouts, STRIP_AXIS_H + 6)]
    return {"head": board_head("DRD"), "strips": strips, "tiles": link_tiles("DRD") + [
        stat(b.t("Drive state"), b.q("DRDDiagnostics", "DriveState", "last"), "none",
             mappings=value_map(DRIVE_STATE), sparkline=False, description="DriveState as DRD sees it."),
        stat(b.t("SOC", "%"), b.q("DRDDiagnostics", "SOC", "last"), "percent", decimals=0,
             description="SOC shown to the driver.")],
        "trends": [trend(b.t("Throttle & regen", "DAC counts"), b.q("MotorCommand", ["ThrottleDAC", "RegenDAC"]),
                         "suffix: counts", vmin=0, vmax=1023, decimals=0,
                         description="DAC values sent to MDI (0 to 1023; MDI caps throttle at 920).")]}


def str_page() -> dict:
    b = Board("STR")
    cls, v_field, t_field, uv_mv, ot_c = MCU["STR"]
    buttons = timeline(b.t("Buttons & switches"), b.q("STRDRDControl", [
        "STRRegenEnabled", "STRCruiseEnabled", "STRLeftTurnSignalEnabled", "STRRightTurnSignalEnabled",
        "STRHornEnabled", "STRPushToTalkEnabled"], "max"), OFF_ON,
        description="Press each control and watch its row turn ON: the steering-wheel check.")
    return {"head": board_head("STR"), "strips": [fault_strip("STR")], "tiles": link_tiles("STR") + [
        stat(with_limits(b.t("MCU Vdd", "mV"), {"low": uv_mv}), b.q(cls, v_field), "suffix: mV",
             steps((None, GREY), (0, RED), (uv_mv, GREY)), decimals=0, description=f"Red below {uv_mv} mV."),
        stat(with_limits(b.t("MCU temp", "°C"), {"high": ot_c}), b.q(cls, t_field), "celsius",
             steps((None, GREY), (ot_c, RED)), decimals=0, description=f"Red at {ot_c} °C.")],
        "trends": [buttons]}


PAGES = {"TEL": tel_page, "MDI": mdi_page, "DRD": drd_page, "STR": str_page}


# ----------------------------------------------------------------------------- layouts
def board_dash(board: str, device: str) -> Dash:
    """Phone: everything in one column, in reading order. iPad: head, a row of tiles, then the
    fault strips (left) beside the trend that explains them (right), all on the first screen."""
    spec = PAGES[board]()
    d = Dash(f"PROD: {board} {DEVICE_NAMES[device]} - {CAR}", uid(device, board), TAGS,
             f"{board} for the pit crew on a {DEVICE_NAMES[device]}: problems first, then the values you check.",
             device=device)
    d.link_to("← Pit", uid(device, "pit"))    # no boards list on phone or iPad: one button back to the pit
    head, head_h = spec["head"]
    if device == "phone":
        head["options"]["text"]["valueSize"] = PHONE_BANNER_PX
        head_h = PHONE_BANNER_H
    d.add(head, w=24, h=head_h)
    tiles = spec["tiles"]
    for t in tiles:
        d.add(tile(t, device), w=24 // len(tiles), h=PHONE_TILE_H if device == "phone" else TILE_H)
    if device == "phone":
        for strip, h in spec["strips"]:
            d.add(strip, h=h)
        for t in spec["trends"]:
            d.add(t, h=TREND_H["phone"])
        return d
    left_h = IPAD_FOLD - head_h - TILE_H
    strips = spec["strips"]
    if left_h // len(strips) < MIN_STRIP_H:      # keep the first strip readable; the rest go under it
        strips, later = strips[:1], strips[1:]
    else:
        later = []
    for i, (strip, _) in enumerate(strips):
        h = left_h // len(strips) + (left_h % len(strips) if i == len(strips) - 1 else 0)
        d.add(strip, w=IPAD_HALF, h=h, below=i > 0)
    first, *rest = spec["trends"]
    top = d.d["panels"][-len(strips)]["gridPos"]
    first["gridPos"] = {"x": IPAD_HALF, "y": top["y"], "w": IPAD_HALF, "h": left_h}
    first["id"] = d.next_id
    d.next_id += 1
    d.d["panels"].append(first)
    d.x, d.y, d.row_h = 0, top["y"] + left_h, 0
    for strip, h in later:
        d.add(strip, w=IPAD_HALF, h=h)
    for t in rest:
        d.add(t, w=IPAD_HALF, h=TREND_H["ipad"])
    return d


def pit_entries(device: str) -> list[dict]:
    return [{"board": Board(n), "uid": uid(device, n), "cls": FAULTS[n][0], "fields": FAULTS[n][1],
             "heartbeat": HEARTBEAT[n][0], "warnings": WARNINGS[n], "labels": FAULT_LABELS} for n in PAGES]


def pit_dash(device: str) -> Dash:
    """The first screen: one row per board (tap to open it), then the live values checked most."""
    d = Dash(f"PROD: Pit {DEVICE_NAMES[device]} - {CAR}", uid(device, "pit"), TAGS,
             f"Pit check on a {DEVICE_NAMES[device]}: every board's status in one table. Tap a board to open it.",
             device=device)
    entries = pit_entries(device)
    table_h = status_table_h(len(entries))
    hide = ("Link", "Uptime") if device == "phone" else ()
    d.add(status_table(f"{CAR}: Board status", entries, hide=hide, narrow=device == "phone"),
          w=24 if device == "phone" else 24 - PIT_SIDE_W, h=table_h)
    # Live values (judgement): motor temperature and drive state, the two a pit crew checks
    # most on these four boards; their trends below.
    mdi, drd = mdi_page(), drd_page()
    side = [mdi["tiles"][2], drd["tiles"][2]]
    for i, p in enumerate(side):
        h = table_h // len(side) + (table_h % len(side) if i == len(side) - 1 else 0)
        d.add(tile(p, device), w=PIT_SIDE_W, h=PHONE_TILE_H if device == "phone" else h,
              beside=i == 0, below=i > 0)
    trend_h = IPAD_FOLD - table_h if device == "ipad" else TREND_H["phone"]
    d.newline()
    d.y = max(d.y, table_h + (0 if device == "ipad" else len(side) * PHONE_TILE_H))
    d.add(mdi["trends"][0], w=IPAD_HALF, h=trend_h)
    d.add(drd["trends"][0], w=IPAD_HALF, h=trend_h)
    return d


def build_all() -> list[Dash]:
    return [f(device) for device in DEVICE_DIRS for f in
            [pit_dash] + [lambda dev, b=b: board_dash(b, dev) for b in BOARDS]]


if __name__ == "__main__":
    root = Path(sys.argv[1] if len(sys.argv) > 1 else ".")
    for dash in build_all():
        folder = root / DEVICE_DIRS[dash.device]
        folder.mkdir(exist_ok=True)
        page = dash.json()["uid"].rsplit("-", 1)[1].upper()
        path = folder / f"{DEVICE_DIRS[dash.device]}_{page}_{CAR}.json"
        dash.write(path)
        print("wrote", path)
