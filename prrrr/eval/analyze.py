import argparse
import json
import statistics
from collections import defaultdict
from pathlib import Path


def quantile(values, q):
    if not values:
        return None
    ordered = sorted(values)
    position = (len(ordered) - 1) * q
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    fraction = position - lower
    return ordered[lower] * (1 - fraction) + ordered[upper] * fraction


def read_json_lines(path):
    path = Path(path)
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--log", default="data/app.log")
    parser.add_argument("--out", default="eval/runs/reliability-analysis.json")
    args = parser.parse_args()
    events = read_json_lines(args.log)

    durations = defaultdict(list)
    errors = defaultdict(int)
    retries = 0
    cache_hits = 0
    cache_misses = 0
    daily_cost = defaultdict(float)
    for event in events:
        stage = event.get("stage") or event.get("operation") or "unknown"
        duration = event.get("duration_ms")
        if duration is not None:
            durations[stage].append(int(duration))
        if event.get("error_kind"):
            errors[event["error_kind"]] += 1
        if event.get("attempt") and int(event["attempt"]) > 1:
            retries += 1
        if event.get("cache_hit") is True:
            cache_hits += 1
        elif event.get("cache_hit") is False:
            cache_misses += 1
        if event.get("cost_usd") is not None:
            day = str(event.get("timestamp", "")[:10])
            daily_cost[day] += float(event["cost_usd"])

    duration_summary = {}
    for stage, values in durations.items():
        duration_summary[stage] = {
            "count": len(values),
            "p50_ms": quantile(values, 0.50),
            "p95_ms": quantile(values, 0.95),
            "max_ms": max(values),
        }

    report = {
        "events": len(events),
        "duration_by_stage": duration_summary,
        "errors_by_kind": dict(errors),
        "retry_attempt_events": retries,
        "cache_hits": cache_hits,
        "cache_misses": cache_misses,
        "cost_usd_by_day": dict(daily_cost),
    }
    output = Path(args.out)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"Analysis written to {output}")


if __name__ == "__main__":
    main()
