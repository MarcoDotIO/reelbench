"""Command line: python -m reelbench <command> [options]

  generate  write synthetic IMDb-format files (default 600,000 titles)
  download  fetch the real IMDb files (non-commercial licence; never commit them)
  load      load a directory of IMDb-format files into the engines
  check     run every query on every engine and compare with the Python oracle
  bench     benchmark with and without secondary indexes; writes results/
  report    draw the charts in results/ from results/bench.csv
  probe     run the semantics probes; writes results/semantics.*
  prefix    compare ways of writing a prefix search; writes results/prefix.md
  explain   print one query's plan on each engine
  show      print one query's SQL and MongoDB pipelines
"""
import argparse
import json
import sys
from pathlib import Path

from . import config, queries

ALL_ENGINES = ",".join(config.ENGINES)


def _engines(text):
    names = [n.strip() for n in text.split(",") if n.strip()]
    for name in names:
        if name not in config.ENGINE_LABELS:
            raise argparse.ArgumentTypeError(f"unknown engine {name!r}")
    return names


def _dataset(args):
    from .data import read_dataset
    types = args.types.split(",") if getattr(args, "types", None) else None
    return read_dataset(args.source, types=types, limit=getattr(args, "limit", 0))


def _relative(path):
    try:
        return str(Path(path).resolve().relative_to(config.ROOT))
    except ValueError:
        return Path(path).name


def cmd_generate(args):
    from .synth import generate
    info = generate(args.out, titles=args.titles, seed=args.seed)
    (Path(args.out) / "SYNTHETIC.json").write_text(json.dumps(info, indent=2) + "\n")
    print(json.dumps(info, indent=2))


def cmd_download(args):
    from .data import download_imdb
    print("IMDb datasets are for personal, non-commercial use. They stay in", args.out)
    for path in download_imdb(args.out):
        print("ready:", path)


def cmd_load(args):
    from . import load
    dataset = _dataset(args)
    print("read", dataset.summary())
    loaders = {"sqlite": load.load_sqlite, "postgres": load.load_postgres,
               "mongo": load.load_mongo}
    wanted = {"mongo" if n.startswith("mongo") else n for n in args.engines}
    for name in ("sqlite", "postgres", "mongo"):
        if name in wanted:
            print(f"loaded {name} in {loaders[name](dataset):.1f}s")


def cmd_check(args):
    from .bench import check
    dataset = _dataset(args) if args.source else None
    failures = check(args.engines, dataset, args.queries)
    print("all engines agree" if not failures else f"{failures} mismatches")
    return 1 if failures else 0


def cmd_bench(args):
    from .bench import benchmark
    dataset = _dataset(args) if args.source else None
    info = None
    if dataset is not None:
        info = {**dataset.summary(), "source": _relative(args.source)}
        synthetic = Path(args.source) / "SYNTHETIC.json"
        if synthetic.is_file():
            generator = json.loads(synthetic.read_text())
            generator.pop("files", None)  # absolute local paths stay out of results/
            info["generator"] = generator
    out = args.out or config.RESULTS_DIR
    records = benchmark(args.engines, dataset, args.queries,
                        configs=args.configs.split(","), min_reps=args.min_reps,
                        max_reps=args.max_reps, budget=args.budget, dataset_info=info,
                        results_dir=out)
    bad = [r for r in records if not r["correct"]]
    print(f"wrote {Path(out) / 'bench.csv'}; {len(bad)} incorrect results")
    return 1 if bad else 0


def cmd_report(args):
    from .report import make_charts
    for path in make_charts():
        print("wrote", path)


def cmd_probe(args):
    from .probe import run_probes, write_probes
    rows, collation = run_probes()
    write_probes(rows, collation)
    width = max(len(r["probe"]) for r in rows)
    print(f"{'probe':<{width}}  {'SQLite':<24} {'PostgreSQL':<28} MongoDB")
    for r in rows:
        print(f"{r['probe']:<{width}}  {r['sqlite']:<24} {r['postgres']:<28} {r['mongodb']}")


def cmd_prefix(args):
    from .prefix import run, write
    rows, collation = run()
    for row in rows:
        print(f"{row['engine']:<11} {row['predicate']:<44} {row['matches']:>6,} "
              f"{row['median_ms']:>8} ms  {row['access path']}")
    print(f"range {collation['range']}: C={collation['C']:,} en_US={collation['en_US']:,}")
    print("wrote", write(rows, collation))


def cmd_explain(args):
    from .bench import open_engines, resolve_params
    from .engines import supports
    query = queries.get(args.query)
    engines = open_engines(args.engines)
    try:
        params = resolve_params(query, engines, json.loads(args.params or "{}"))
        for name, engine in engines.items():
            if supports(engine, query):
                print(f"===== {config.ENGINE_LABELS[name]}")
                print(engine.explain(query, params).text, end="\n\n")
    finally:
        for engine in engines.values():
            engine.close()


def cmd_show(args):
    query = queries.get(args.query)
    params = query.params(json.loads(args.params or "{}"))
    print(f"-- {query.title}: {query.question}\n-- SQL (SQLite and PostgreSQL)")
    print(query.sql.strip())
    models = ["ref", "embed"] + (["ref_alt"] if query.has_alt else [])
    for model in models:
        collection, pipeline = query.pipeline(params, model)
        print(f"\n// MongoDB {model}: db.{collection}.aggregate(")
        print(json.dumps(pipeline, indent=2, ensure_ascii=False, default=str) + ")")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="reelbench", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("generate", help="write synthetic IMDb-format files")
    p.add_argument("--out", type=Path, default=config.DATA_DIR / "synthetic")
    p.add_argument("--titles", type=int, default=600_000)
    p.add_argument("--seed", type=int, default=2026)
    p.set_defaults(fn=cmd_generate)

    p = sub.add_parser("download", help="fetch the real IMDb files")
    p.add_argument("--out", type=Path, default=config.DATA_DIR / "imdb")
    p.set_defaults(fn=cmd_download)

    def source_options(p, required):
        p.add_argument("--source", type=Path, required=required,
                       default=None if not required else config.DATA_DIR / "synthetic",
                       help="directory holding title.basics.tsv.gz and title.ratings.tsv.gz")
        p.add_argument("--types", help="comma-separated IMDb titleType values to keep")
        p.add_argument("--limit", type=int, default=0, help="maximum titles (0 = all)")

    p = sub.add_parser("load", help="load IMDb-format files into the engines")
    source_options(p, required=False)
    p.set_defaults(source=config.DATA_DIR / "synthetic")
    p.add_argument("--engines", type=_engines, default=["sqlite", "postgres", "mongo_ref"])
    p.set_defaults(fn=cmd_load)

    for name, fn, helptext in (("check", cmd_check, "compare every engine with the oracle"),
                               ("bench", cmd_bench, "benchmark with and without indexes")):
        p = sub.add_parser(name, help=helptext)
        source_options(p, required=False)
        p.add_argument("--engines", type=_engines,
                       default=_engines(ALL_ENGINES + ",mongo_ref_alt"))
        p.add_argument("--queries", nargs="*", choices=list(queries.BY_KEY), default=None)
        if name == "bench":
            p.add_argument("--configs", default="baseline,indexed")
            p.add_argument("--min-reps", type=int, default=5)
            p.add_argument("--max-reps", type=int, default=40)
            p.add_argument("--budget", type=float, default=1.5,
                           help="seconds of repeated runs per query and engine")
            p.add_argument("--out", type=Path, default=None,
                           help="results directory (default results/)")
        p.set_defaults(fn=fn)

    p = sub.add_parser("report", help="draw charts from results/bench.csv")
    p.set_defaults(fn=cmd_report)

    p = sub.add_parser("probe", help="run the semantics probes")
    p.set_defaults(fn=cmd_probe)

    p = sub.add_parser("prefix", help="prefix-search predicates vs. index use")
    p.set_defaults(fn=cmd_prefix)

    for name, fn in (("explain", cmd_explain), ("show", cmd_show)):
        p = sub.add_parser(name, help=f"{name} one query")
        p.add_argument("query", choices=list(queries.BY_KEY))
        p.add_argument("--params", help='JSON overrides, e.g. \'{"genre": "Western"}\'')
        if name == "explain":
            p.add_argument("--engines", type=_engines,
                           default=_engines(ALL_ENGINES + ",mongo_ref_alt"))
        p.set_defaults(fn=fn)

    args = parser.parse_args(argv)
    return args.fn(args) or 0


if __name__ == "__main__":
    sys.exit(main())
