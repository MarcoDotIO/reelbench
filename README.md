# ReelBench: one movie dataset, three database engines

ReelBench loads the same IMDb-format movie data into **SQLite**,
**PostgreSQL** and **MongoDB** (two document designs), asks all of them the
same eight questions, and measures three things:

1. **Correctness.** Every engine's answer is compared row by row with a
   plain-Python oracle, with and without indexes.
2. **Plans and indexes.** Each timing comes with the plan that produced it,
   for a primary-key-only configuration and with one shared set of secondary
   indexes.
3. **Semantics and robustness.** Live probes show where the engines'
   semantics differ (NULLs, rounding, collation, overflow). A replica-set
   failover experiment counts acknowledged writes lost under `w:1` and
   `w:majority`.

It is a final project for *Advanced Database System Design* (Kent State,
Fall 2026, [course site](https://kentcs.github.io/advanced-database/)). The
write-up is in **[docs/paper.md](docs/paper.md)**
([PDF](docs/paper.pdf)).

![Median latency heatmap](results/latency.png)

## Results at a glance

Measured on 1,000,000 synthetic IMDb-format titles (details and caveats are
in the paper):

* **Correctness:** all 68 query × engine × index-configuration result sets
  match the Python oracle row for row. Getting there required explicit
  tie-breakers, `COLLATE "C"` and no in-engine rounding (`results/semantics.md`).
* **Selective index:** a prefix search ran 61× (PostgreSQL) to 658× (SQLite)
  faster.
* **Unselective index:** made SQLite 2–5× *slower* (random lookups through a
  2 MB page cache), while PostgreSQL's bitmap scans stayed neutral.
* **MongoDB data model:** `$lookup` costs about 60 µs per document. The
  referenced model took 13–25 s on whole-table aggregates; embedded took
  0.26–0.6 s; PostgreSQL took 0.06–0.17 s.
* **Pipeline order:** starting Q4 from `ratings` was 2.7× faster; the same
  rewrite made Q3 1.5× slower.
* **Failover:** a partitioned primary lost 43% of its `w:1`-acknowledged
  writes in rollback; `w:majority` lost none.

## Quick start

Requirements: Python 3.11+, Docker with Compose.

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt

docker compose -p reelbench up -d --wait           # PostgreSQL 17 + MongoDB 8.0 on 127.0.0.1

python -m reelbench generate --titles 1000000      # synthetic IMDb-format files (~15 s)
python -m reelbench load --engines sqlite,postgres,mongo_ref   # ~40 s
python -m reelbench check --source data/synthetic  # every engine vs. the Python oracle
streamlit run app.py                               # the dashboard
```

To reproduce the paper's measurements (about 30 minutes, mostly the `$lookup` queries):

```bash
python -m reelbench bench --source data/synthetic  # writes results/bench.csv, plans.md
python -m reelbench probe                          # writes results/semantics.*
python -m reelbench prefix                         # writes results/prefix.md
SQLITE_CACHE_MB=256 python -m reelbench bench --source data/synthetic \
    --engines sqlite --out results/sqlite_cache_256mb   # SQLite with a bigger page cache
python failover/experiment.py --trials 3           # writes results/failover.*
python -m reelbench report                         # draws results/*.png
pip install -r docs/requirements.txt && python docs/build_pdf.py   # docs/paper.pdf
```

### Using the real IMDb data

The synthetic files have the same names and columns as IMDb's own. You can
also run everything on IMDb's data:

```bash
python -m reelbench download                         # ~200 MB into data/imdb/
python -m reelbench load --source data/imdb --types movie,tvMovie --engines sqlite,postgres,mongo_ref
python -m reelbench check --source data/imdb --types movie,tvMovie
```

IMDb licenses these files for personal, non-commercial use only. That is why
this repository ships a generator instead of data, and why `data/` is
git-ignored.

## Commands

| command | what it does |
|---|---|
| `generate` | deterministic synthetic `title.basics.tsv.gz` / `title.ratings.tsv.gz` (seeded) |
| `download` | fetch the real IMDb files |
| `load` | load a directory of IMDb-format files into SQLite, PostgreSQL and MongoDB |
| `check` | run every query on every engine; compare with the oracle |
| `bench` | time every query × engine, with and without secondary indexes; save plans |
| `report` | draw the figures in `results/` |
| `probe` | run the semantics probes on the live engines |
| `prefix` | compare ways of writing a prefix search and whether each uses the index |
| `show Q` | print one query's SQL and its MongoDB pipelines |
| `explain Q` | print one query's plan on every engine |

Engines are `sqlite`, `postgres`, `mongo_ref` (titles + ratings joined with
`$lookup`, as in the course), `mongo_embed` (rating embedded in each title)
and `mongo_ref_alt` (referenced, but the pipeline starts from `ratings`).

Connection settings come from environment variables (`SQLITE_PATH`,
`DATABASE_URL`, `PG_SCHEMA`, `MONGODB_URI`, `MONGODB_DATABASE`). Their
defaults match `docker-compose.yml`. The passwords there are for local lab
use only, and both servers listen on 127.0.0.1 only.

## The eight questions

| | question | what it exercises |
|---|---|---|
| Q1 | one title by id | primary keys, client/server round trip, `$lookup` vs. embedding |
| Q2 | most-voted movies with a title prefix | b-tree range scans, **collation** |
| Q3 | top-rated movies in a genre | junction table vs. multikey index, join order |
| Q4 | count / mean rating / votes per decade | `GROUP BY` vs. `$group` |
| Q5 | best movies of each year | `DENSE_RANK()` vs. `$setWindowFields` |
| Q6 | movies per year, change, running total | `LAG`, running `SUM` vs. `$shift`, windowed `$sum` |
| Q7 | most common genre pairs | self-join vs. double `$unwind` |
| Q8 | runtime histogram | `CASE` vs. `$bucket` |

`python -m reelbench show q5_rank_by_year` prints the SQL and pipelines.

## Layout

```
reelbench/          the package
  synth.py          deterministic IMDb-format generator
  data.py           TSV reader (real or synthetic) and IMDb downloader
  schema.py         relational DDL, document models, the shared index set
  load.py           transactional loaders (SQLite, PostgreSQL COPY, MongoDB bulk)
  queries.py        the catalog: SQL + referenced/embedded/ratings-first pipelines
  engines.py        run / explain / set_indexes for each engine
  oracle.py         pure-Python answers (the test oracle)
  compare.py        driver-type normalization and row-by-row comparison
  bench.py          correctness check and benchmark harness
  probe.py          semantics probes
  prefix.py         prefix-predicate / collation experiment
  report.py         figures
  cli.py            python -m reelbench ...
app.py              Streamlit dashboard
failover/           replica-set partition experiment (see failover/README.md)
tests/              pytest: generator, catalog, every engine vs. oracle
results/            measurements and figures used in the paper
docs/paper.md       the write-up
```

## Tests

```bash
pytest -q     # 225 tests; PostgreSQL/MongoDB tests skip if the servers are down
```

CI (`.github/workflows/tests.yml`) runs the full suite against PostgreSQL and
MongoDB service containers, then runs the probes and an end-to-end smoke test.

## Course topics → where they appear

| course chapter | in ReelBench |
|---|---|
| 0a SQL review, ACID | transactional loads (all-or-nothing), `w:majority` vs. `w:1` |
| 1–2 SQLite, SQL in Python | `engines.SQLiteEngine`, `sqlite3`, `STRICT` tables |
| 3, 10 Web apps / Streamlit | `app.py` |
| 5, 7 Constraints | `CHECK`, `NOT NULL`, foreign keys, composite primary keys; `tests/test_engines.py` |
| 9 Optimization | `EXPLAIN QUERY PLAN`, index on/off benchmark, Python-vs-SQL oracle |
| 11–14 MongoDB, indexes | referenced vs. embedded models, multikey indexes, `explain("executionStats")` |
| 15 PostgreSQL | `COPY` loading, `EXPLAIN (ANALYZE, BUFFERS)`, window functions, collations |
| 16 Local MongoDB server | Docker Compose server with authentication, bound to localhost |
| 17 Aggregation pipelines | every query as a pipeline, `$lookup`, `$setWindowFields`, `$bucket` |
| Robustness (replica sets) | `failover/`: partition, election, rollback, write concerns |

## License

MIT for the code. The synthetic data is generated and free to share. IMDb
data keeps IMDb's own terms.
