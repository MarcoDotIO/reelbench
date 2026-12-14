"""Correctness check and benchmark harness.

For each index configuration ("baseline" = primary keys only, "indexed" =
the shared secondary indexes) and each query, every engine:

1. runs once to warm caches, and its rows are compared with the reference
   answer (the Python oracle when the dataset is available);
2. runs repeatedly until it has at least ``min_reps`` timings and has used
   its time budget (or hit ``max_reps``); the median is reported;
3. explains the query, so each timing is paired with the plan that produced it.

Times are wall-clock times as an application sees them: they include the
client driver, the network hop to the server, and building Python objects.
"""
import csv
import json
import os
import platform
import sqlite3
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path

from . import compare, config, oracle, queries
from .engines import MongoEngine, PostgresEngine, open_engine, supports

CONFIGS = ("baseline", "indexed")
INDEX_OWNERS = ("sqlite", "postgres", "mongo_ref", "mongo_embed")  # mongo_ref_alt shares mongo_ref


def time_runs(fn, min_reps=5, max_reps=40, budget=1.5):
    timings = []
    started = time.perf_counter()
    while len(timings) < max_reps and (len(timings) < min_reps
                                       or time.perf_counter() - started < budget):
        t0 = time.perf_counter()
        fn()
        timings.append(time.perf_counter() - t0)
    return timings


def _cpu_model():
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor()


def resolve_params(query, engines, overrides=None):
    params = query.params(overrides)
    if "title_id" in params and params["title_id"] is None:
        params["title_id"] = next(iter(engines.values())).most_voted_title()
    return params


def engine_versions(engines):
    versions = {"python": platform.python_version()}
    for name, engine in engines.items():
        if name == "sqlite":
            versions["sqlite"] = sqlite3.sqlite_version
        elif isinstance(engine, PostgresEngine):
            versions["postgres"] = engine.connection.execute("SHOW server_version").fetchone()[
                "server_version"]
        elif isinstance(engine, MongoEngine):
            versions["mongodb"] = engine.client.server_info()["version"]
    return versions


def open_engines(names):
    engines = {}
    for name in names:
        try:
            engines[name] = open_engine(name)
        except Exception as error:  # report and continue with the engines we have
            print(f"skipping {name}: {type(error).__name__}: {error}")
    return engines


def check(engine_names, dataset=None, query_keys=None, overrides=None, out=print):
    """Run each query once per engine and compare with the oracle (or SQLite)."""
    engines = open_engines(engine_names)
    selected = [queries.get(k) for k in query_keys] if query_keys else queries.QUERIES
    failures = 0
    try:
        for query in selected:
            params = resolve_params(query, engines, (overrides or {}).get(query.key))
            reference = (oracle.answer(query, dataset, params) if dataset
                         else next(iter(engines.values())).run(query, params))
            cells = []
            for name, engine in engines.items():
                if not supports(engine, query):
                    continue
                result = compare.compare(reference, engine.run(query, params), query.columns)
                failures += not result.equal
                cells.append(f"{name}: {'ok' if result.equal else 'MISMATCH ' + result.detail}")
            out(f"{query.key:<20} {len(reference):>5} rows | " + " | ".join(cells))
    finally:
        for engine in engines.values():
            engine.close()
    return failures


def benchmark(engine_names, dataset=None, query_keys=None, configs=CONFIGS,
              results_dir=None, min_reps=5, max_reps=40, budget=1.5, out=print,
              dataset_info=None):
    results_dir = Path(results_dir or config.RESULTS_DIR)
    results_dir.mkdir(parents=True, exist_ok=True)
    engines = open_engines(engine_names)
    selected = [queries.get(k) for k in query_keys] if query_keys else queries.QUERIES
    records, plans = [], []
    meta = {
        "started": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "machine": {"platform": platform.platform(), "processor": _cpu_model(),
                    "cpus": os.cpu_count(), "load_at_start": os.getloadavg()},
        "versions": engine_versions(engines),
        "dataset": dataset_info or (dataset.summary() if dataset else None),
        "settings": {"min_reps": min_reps, "max_reps": max_reps, "budget_s": budget},
    }
    try:
        for config_name in configs:
            out(f"== {config_name}: {'creating' if config_name == 'indexed' else 'dropping'} "
                "secondary indexes")
            for name in INDEX_OWNERS:
                if name in engines:
                    t0 = time.perf_counter()
                    engines[name].set_indexes(config_name == "indexed")
                    out(f"   {name}: {time.perf_counter() - t0:.1f}s")
            for query in selected:
                params = resolve_params(query, engines)
                reference = oracle.answer(query, dataset, params) if dataset else None
                for name, engine in engines.items():
                    if not supports(engine, query):
                        continue
                    t0 = time.perf_counter()
                    rows = engine.run(query, params)  # warm-up and correctness
                    warmup = time.perf_counter() - t0
                    if reference is None:
                        reference = rows
                    verdict = compare.compare(reference, rows, query.columns)
                    # Very slow queries (several seconds each) get 3 timed runs, not 5.
                    reps = min(min_reps, 3) if warmup > 3 else min_reps
                    timings = time_runs(lambda: engine.run(query, params),
                                        reps, max_reps, budget)
                    plan = engine.explain(query, params)
                    record = {
                        "config": config_name, "query": query.key, "engine": name,
                        "median_ms": round(statistics.median(timings) * 1000, 3),
                        "min_ms": round(min(timings) * 1000, 3),
                        "max_ms": round(max(timings) * 1000, 3),
                        "reps": len(timings), "rows": len(rows),
                        "correct": verdict.equal, "check": verdict.detail,
                        "secondary_index": plan.uses_secondary_index,
                        "indexes": " ".join(dict.fromkeys(plan.indexes)),
                        "full_scans": " ".join(dict.fromkeys(plan.full_scans)),
                        # 1-minute load average when the timings finished: a check on
                        # interference from other work on the same machine.
                        "load_1m": round(os.getloadavg()[0], 2),
                    }
                    records.append(record)
                    plans.append({**record, "params": params, "plan": plan.text})
                    flag = "" if verdict.equal else f"  MISMATCH: {verdict.detail}"
                    out(f"   {query.key:<20} {name:<14} {record['median_ms']:>10.2f} ms "
                        f"x{record['reps']:<3} idx={record['secondary_index']!s:<5}{flag}")
    finally:
        for engine in engines.values():
            engine.close()
    meta["finished"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    meta["machine"]["load_at_end"] = os.getloadavg()
    write_results(results_dir, records, plans, meta)
    return records


def write_results(results_dir, records, plans, meta):
    with (results_dir / "bench.csv").open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(records[0]))
        writer.writeheader()
        writer.writerows(records)
    (results_dir / "bench_meta.json").write_text(json.dumps(meta, indent=2, default=str) + "\n")
    lines = ["# Query plans captured during the benchmark", "",
             "Generated by `python -m reelbench bench`. One section per query; "
             "each engine's plan is shown for both index configurations.", ""]
    for query in queries.QUERIES:
        entries = [p for p in plans if p["query"] == query.key]
        if not entries:
            continue
        lines += [f"## {query.title}", "", query.question, "",
                  f"Parameters: `{json.dumps(entries[0]['params'], default=str)}`", ""]
        for entry in entries:
            lines += [f"### {entry['engine']} / {entry['config']} "
                      f"({entry['median_ms']} ms median)", "", "```text", entry["plan"], "```", ""]
    (results_dir / "plans.md").write_text("\n".join(lines))
