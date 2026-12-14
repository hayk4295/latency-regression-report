# Latency Regression Report

A local Python CLI to compare recorded HTTP request timings from a baseline and a candidate build. It computes route-level success latencies and error-rate deltas, flags threshold regressions, and reports when there is too little data to compare. It does not make network requests.

Requires Python 3.10+; no extra dependencies.

    python compare.py --baseline baseline.csv --candidate candidate.csv
    python compare.py --baseline baseline.csv --candidate candidate.csv --json

The input is UTF-8 CSV with exactly three fields: `route,status,latency_ms`. Use a stable route template such as `GET /users/{id}` rather than identifiers or sensitive URLs. Each row corresponds to one observation. Measurements must use the same environment, traffic mix, and units on both sides for the comparison to be useful.

## Reading the report

- p50 and p95 use nearest-rank percentiles calculated from successful responses (HTTP 200–399 in this tool). Other statuses count toward the error rate and are not in the latency distribution.
- `--min-samples` sets the per-side minimum (default 5). Latency needs that many successful requests on each side; error-rate comparison uses all requests. Five is convenient for the example, not a recommendation for production gate sizing.
- `--max-p95-increase-percent` compares relative p95 change (default 15%). `--max-error-increase-pp` compares the absolute error-rate change in percentage points (default 2). Exactly equal to a threshold is permitted.
- A missing route, too few samples, or an unusable zero-latency baseline cannot silently pass. If a metric still shows a regression despite another metric’s gap, the regression wins.
- Exit codes: **0** pass, **1** regression, **2** invalid data/options, **3** inconclusive. These thresholds are heuristics; the tool does not test statistical significance.

## Exercise

Run the bundled example. The cart route should flag both p95 and errors; the health route should pass. Copy the candidate CSV, change its `85` ms cart observation to `60`, then rerun against the copy. The p95 warning should clear while the error-rate warning remains. Remove the failing cart row and rerun to see the candidate pass.

## Tests

    python -m unittest discover -v
