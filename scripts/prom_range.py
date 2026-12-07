"""Read-only: run a Prometheus range query and print each series as runs of equal values.

Used to see why an alert flapped: when a series held a value, and where it had no data.

Usage:
  uv run python scripts/prom_range.py 'ALERTS{alertname="PodCrashLooping"}'
  uv run python scripts/prom_range.py 'up{job=~".*state-metrics.*"}' --start 2026-12-07T10:40:00Z --end 2026-12-07T11:05:00Z
  uv run python scripts/prom_range.py 'process_start_time_seconds' --as-time

Output per series: its labels, then lines like "10:46:00-10:49:00  1" (UTC). "no data" marks a
gap with no samples (series absent: for kube-state-metrics, usually "condition not true now").
Needs the Prometheus port-forward (PROM_URL in .env, default http://localhost:9090).
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))  # make 'agent' importable when run as a script

from agent.config import PROM_URL  # noqa: E402  (loads .env)

NOISY_LABELS = {"endpoint", "instance", "service", "uid", "prometheus"}


def utc(ts: float) -> datetime:
    return datetime.fromtimestamp(ts, tz=timezone.utc)


def parse_time(s: str) -> float:
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


def runs(values: list, start: float, end: float, step: float) -> list[tuple[float, float, str]]:
    """Collapse [(ts, value), ...] into (from, to, value) runs, with "no data" for gaps."""
    out: list[list] = []
    gap = step * 1.5
    for ts_raw, v in values:
        ts = float(ts_raw)
        prev_end = out[-1][1] if out else None
        if prev_end is None and ts - start > gap:
            out.append([start, ts - step, "no data"])
        elif prev_end is not None and ts - prev_end > gap:
            out.append([prev_end + step, ts - step, "no data"])
        if out and out[-1][2] == v and ts - out[-1][1] <= gap:
            out[-1][1] = ts
        else:
            out.append([ts, ts, v])
    if not out:
        return [(start, end, "no data")]
    if end - out[-1][1] > gap:
        out.append([out[-1][1] + step, end, "no data"])
    return [tuple(r) for r in out]


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("query")
    p.add_argument("--start", default="2026-12-07T10:40:00Z")
    p.add_argument("--end", default="2026-12-07T11:05:00Z")
    p.add_argument("--step", type=float, default=15, help="seconds (default 15)")
    p.add_argument("--as-time", action="store_true", help="print values as UTC times (for *_start_time_seconds)")
    a = p.parse_args()

    start, end = parse_time(a.start), parse_time(a.end)
    qs = urllib.parse.urlencode({"query": a.query, "start": start, "end": end, "step": a.step})
    with urllib.request.urlopen(f"{PROM_URL}/api/v1/query_range?{qs}", timeout=30) as r:
        body = json.load(r)
    if body.get("status") != "success":
        sys.exit(f"Prometheus error: {body}")

    result = body["data"]["result"]
    print(f"{a.query}   {utc(start):%H:%M:%S}-{utc(end):%H:%M:%S} UTC, step {a.step:g}s, {len(result)} series")
    for s in result:
        labels = {k: v for k, v in s["metric"].items() if k not in NOISY_LABELS}
        print("\n" + ", ".join(f"{k}={v}" for k, v in sorted(labels.items())))
        for f, t, v in runs(s["values"], start, end, a.step):
            if a.as_time and v != "no data":
                v = f"{utc(float(v)):%Y-%m-%d %H:%M:%S} UTC"
            print(f"  {utc(f):%H:%M:%S}-{utc(t):%H:%M:%S}  {v}")


if __name__ == "__main__":
    main()
