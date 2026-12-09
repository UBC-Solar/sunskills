#!/usr/bin/env python3
"""
check_panels_live.py: run every panel query of one or more dashboards through a Grafana
instance and report panels that return no rows ("No data").

Usage:
  GRAFANA_URL=http://localhost:3000 GRAFANA_AUTH=admin:password \
    python check_panels_live.py --from now-5m dashboard.json [...]

GRAFANA_AUTH is "user:password" (basic auth) or a service-account token ("glsa_...").

With no Grafana to hand (e.g. only a read token for someone else's InfluxDB), run the same
queries straight on InfluxDB. --show prints the first rows, so you can read the banner text:
  INFLUX_URL=http://host:8086 INFLUX_ORG="UBC Solar" INFLUX_TOKEN_FILE=~/token \
    python check_panels_live.py --influx --show --from now-5m dashboard.json [...]

Exit code 1 if any panel is empty. Stdlib only.
"""
import argparse
import base64
import json
import os
import sys
import urllib.parse
import urllib.request
from pathlib import Path


def iter_panels(panels):
    for p in panels:
        if p.get("type") == "row":
            yield from iter_panels(p.get("panels", []))
        else:
            yield p


def ds_query(url, auth, target, t_from, t_to):
    body = {"queries": [{"refId": target.get("refId", "A"), "datasource": target["datasource"],
                         "query": target["query"], "intervalMs": 1000, "maxDataPoints": 500}],
            "from": t_from, "to": t_to}
    req = urllib.request.Request(f"{url}/api/ds/query", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    if auth.startswith("glsa_"):
        req.add_header("Authorization", f"Bearer {auth}")
    else:
        req.add_header("Authorization", "Basic " + base64.b64encode(auth.encode()).decode())
    with urllib.request.urlopen(req, timeout=30) as r:
        res = json.load(r)["results"]
    out = next(iter(res.values()))
    if out.get("error"):
        return -1, out["error"]
    rows = 0
    series = 0
    for fr in out.get("frames", []):
        vals = fr.get("data", {}).get("values", [])
        if vals and vals[0]:
            rows += len(vals[0])
            series += 1
    return rows, f"{series} series"


def flux_time(t: str) -> str:
    """Grafana relative time ('now', 'now-5m') -> Flux ('now()', '-5m'). Absolute times pass through."""
    if t == "now":
        return "now()"
    return t[len("now"):] if t.startswith("now-") else t


def with_grafana_vars(query: str, t_from: str, t_to: str, window: str = "1s") -> str:
    """Define the `v` record Grafana injects. An option must come after the imports."""
    opt = (f"option v = {{timeRangeStart: {flux_time(t_from)}, timeRangeStop: {flux_time(t_to)}, "
           f"windowPeriod: {window}}}")
    lines = query.split("\n")
    n_imports = sum(1 for ln in lines if ln.startswith("import "))
    last_import = max((i for i, ln in enumerate(lines) if ln.startswith("import ")), default=-1)
    if n_imports != last_import + 1:
        raise ValueError("imports are not the first lines of the query")
    return "\n".join(lines[:n_imports] + [opt] + lines[n_imports:])


def influx_query(url: str, org: str, token: str, target: dict, t_from: str, t_to: str, show: int = 0):
    """Run one panel query on InfluxDB. Returns (data rows, info) like ds_query."""
    req = urllib.request.Request(
        f"{url}/api/v2/query?" + urllib.parse.urlencode({"org": org}),
        data=with_grafana_vars(target["query"], t_from, t_to).encode(), method="POST",
        headers={"Authorization": f"Token {token}", "Content-Type": "application/vnd.flux",
                 "Accept": "application/csv"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            text = r.read().decode()
    except urllib.error.HTTPError as e:
        return -1, e.read().decode()[:300]
    # Each table block is a header line then data lines; blocks are separated by a blank line.
    blocks = [b.splitlines() for b in text.replace("\r\n", "\n").split("\n\n") if b.strip()]
    data = [ln for b in blocks for ln in b[1:]]
    # Tables with the same columns share a block, so count distinct table ids, not blocks.
    series = sum(len({ln.split(",")[b[0].split(",").index("table")] for ln in b[1:]}) for b in blocks)
    info = f"{series} series"
    if show and data:
        info += "\n" + "\n".join(f"        {b[0]}\n        {b[-1]}" for b in blocks[:show])
    return len(data), info


def influx_settings() -> tuple[str, str, str]:
    url = os.environ.get("INFLUX_URL", "http://localhost:8086").rstrip("/")
    org = os.environ.get("INFLUX_ORG", "")
    token = os.environ.get("INFLUX_TOKEN", "")
    if os.environ.get("INFLUX_TOKEN_FILE"):
        token = Path(os.environ["INFLUX_TOKEN_FILE"]).expanduser().read_text().strip()
    if not org or not token:
        sys.exit("--influx needs INFLUX_ORG and INFLUX_TOKEN (or INFLUX_TOKEN_FILE)")
    return url, org, token


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--influx", action="store_true", help="query InfluxDB directly instead of Grafana")
    ap.add_argument("--show", type=int, nargs="?", const=8, default=0,
                    help="with --influx: print the header and last row of up to N result blocks per query")
    ap.add_argument("--from", dest="t_from", default="now-5m")
    ap.add_argument("--to", dest="t_to", default="now")
    ap.add_argument("dashboards", nargs="+")
    a = ap.parse_args()
    url = os.environ.get("GRAFANA_URL", "http://localhost:3000").rstrip("/")
    auth = os.environ.get("GRAFANA_AUTH", "admin:admin")
    influx = influx_settings() if a.influx else None
    empty = 0
    for path in a.dashboards:
        d = json.loads(Path(path).read_text())
        print(f"== {d['title']}")
        for p in iter_panels(d["panels"]):
            for t in p.get("targets", []):
                try:
                    if influx:
                        rows, info = influx_query(*influx, t, a.t_from, a.t_to, a.show)
                    else:
                        rows, info = ds_query(url, auth, t, a.t_from, a.t_to)
                except Exception as e:  # noqa: BLE001
                    rows, info = -1, str(e)
                ok = rows > 0
                empty += not ok
                print(f"  {'OK   ' if ok else 'EMPTY'} {p['title']} [{t.get('refId')}]: "
                      f"{rows if rows >= 0 else 'error'} rows, {info}")
    print(f"{empty} empty panel queries")
    sys.exit(1 if empty else 0)


if __name__ == "__main__":
    main()
