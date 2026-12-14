"""Compare two sets of recorded request timings and flag possible regressions."""
from __future__ import annotations

import argparse
from collections import defaultdict
import csv
import io
import json
import math
from pathlib import Path
import re
import sys

MAX_BYTES = 8 * 1024 * 1024
MAX_ROWS = 100_000
MAX_ROUTES = 2_000


def load_csv(path: Path):
    with path.open("rb") as f:
        raw = f.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("CSV exceeds 8 MiB")
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
    needed = {"route", "status", "latency_ms"}
    if reader.fieldnames is None or set(reader.fieldnames) != needed or len(reader.fieldnames) != len(needed):
        raise ValueError("CSV header must have exactly route,status,latency_ms")
    grouped = defaultdict(list)
    for i, row in enumerate(reader, start=1):
        if i > MAX_ROWS:
            raise ValueError("CSV exceeds 100,000 request rows")
        if None in row or any(row[k] is None for k in needed):
            raise ValueError(f"row {i}: wrong number of fields")
        route = row["route"].strip()
        if not route or len(route) > 200 or not route.isprintable():
            raise ValueError(f"row {i}: invalid route")
        if route not in grouped and len(grouped) >= MAX_ROUTES:
            raise ValueError("CSV exceeds 2,000 distinct routes; use stable route templates")
        try:
            if not re.fullmatch(r"[1-5][0-9][0-9]", row["status"].strip()):
                raise ValueError
            status = int(row["status"])
            latency = float(row["latency_ms"])
            if not 0 <= latency <= 3_600_000:
                raise ValueError
        except ValueError:
            raise ValueError(f"row {i}: expected HTTP status 100–599 and finite nonnegative latency in ms") from None
        grouped[route].append((status, latency))
    return grouped


def nearest_rank(sorted_values, q):
    if not sorted_values:
        return None
    return sorted_values[math.ceil(q * len(sorted_values)) - 1]


def measures(requests):
    values = sorted(latency for status, latency in requests if 200 <= status < 400)
    return {
        "requests": len(requests), "successful": len(values),
        "error_rate_percent": 100 * (len(requests) - len(values)) / len(requests) if requests else None,
        "p50_success_ms": nearest_rank(values, .50), "p95_success_ms": nearest_rank(values, .95),
    }


def exceeds(value, threshold):
    return value > threshold and not math.isclose(value, threshold, rel_tol=1e-9, abs_tol=1e-9)


def compare(baseline, candidate, min_samples, max_latency, max_errors):
    rows = []
    for route in sorted(baseline.keys() | candidate.keys()):
        a, b = measures(baseline.get(route, [])), measures(candidate.get(route, []))
        reasons, gaps = [], []
        latency_change, error_delta = None, None
        if not a["requests"]:
            gaps.append("candidate_only_route")
        elif not b["requests"]:
            gaps.append("baseline_only_route")
        else:
            if min(a["requests"], b["requests"]) >= min_samples:
                error_delta = b["error_rate_percent"] - a["error_rate_percent"]
                if exceeds(error_delta, max_errors):
                    reasons.append("error_rate_increase")
            else:
                gaps.append("insufficient_total_requests")
            if min(a["successful"], b["successful"]) >= min_samples:
                old, new = a["p95_success_ms"], b["p95_success_ms"]
                if old > 0:
                    latency_change = 100 * (new - old) / old
                    if not math.isfinite(latency_change):
                        latency_change = None
                        reasons.append("p95_change_exceeds_numeric_range")
                    elif exceeds(latency_change, max_latency):
                        reasons.append("p95_latency_increase")
                elif new == 0:
                    latency_change = 0.0
                else:
                    gaps.append("nonzero_candidate_vs_zero_baseline_p95")
            else:
                gaps.append("insufficient_successful_requests")
        rows.append({
            "route": route, "verdict": "regression" if reasons else "inconclusive" if gaps else "pass",
            "baseline": a, "candidate": b,
            "p95_change_percent": None if latency_change is None else round(latency_change, 4),
            "error_rate_change_pp": None if error_delta is None else round(error_delta, 4),
            "regressions": reasons, "comparison_gaps": gaps,
        })
    verdict = ("regression" if any(x["verdict"] == "regression" for x in rows) else
               "inconclusive" if not rows or any(x["verdict"] == "inconclusive" for x in rows) else "pass")
    return {
        "verdict": verdict, "minimum_samples_per_side": min_samples,
        "thresholds": {"p95_increase_percent": max_latency, "error_increase_pp": max_errors},
        "routes": rows,
    }


def pretty(report):
    print(f"Result: {report['verdict']}")
    if not report["routes"]:
        print("No request rows to compare.")
    for row in report["routes"]:
        a, b = row["baseline"], row["candidate"]
        flags = ", ".join(row["regressions"] + row["comparison_gaps"]) or "no threshold exceeded"
        print(f"{row['route']} | {row['verdict']} | "
              f"p95 {a['p95_success_ms']} → {b['p95_success_ms']} ms | "
              f"{a['requests']} → {b['requests']} requests | {flags}")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--baseline", required=True, type=Path)
    p.add_argument("--candidate", required=True, type=Path)
    p.add_argument("--min-samples", type=int, default=5)
    p.add_argument("--max-p95-increase-percent", type=float, default=15.0)
    p.add_argument("--max-error-increase-pp", type=float, default=2.0)
    p.add_argument("--json", action="store_true")
    args = p.parse_args()
    try:
        if not 1 <= args.min_samples <= MAX_ROWS:
            raise ValueError("min-samples must be 1–100000")
        if not 0 <= args.max_p95_increase_percent <= 100000 or not 0 <= args.max_error_increase_pp <= 100:
            raise ValueError("invalid percentage thresholds")
        result = compare(load_csv(args.baseline), load_csv(args.candidate), args.min_samples,
                         args.max_p95_increase_percent, args.max_error_increase_pp)
    except (OSError, ValueError, csv.Error) as exc:
        print(f"Cannot compare measurements: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(result, indent=2, allow_nan=False))
    else:
        pretty(result)
    return {"pass": 0, "regression": 1, "inconclusive": 3}[result["verdict"]]


if __name__ == "__main__":
    raise SystemExit(main())
