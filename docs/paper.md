# ReelBench: One Movie Dataset, Three Database Engines

*Correctness, query plans, data models and failure behaviour of SQLite,
PostgreSQL and MongoDB on the same questions*

**Author:** Marcus Arnett · Advanced Database System Design (Kent State
University, Fall 2026) · Code: <https://github.com/MarcoDotIO/reelbench>

## Abstract

The course moves one dataset, IMDb's titles and ratings, through SQLite,
PostgreSQL and MongoDB, one engine per unit. ReelBench puts the three side
by side under controlled conditions. It loads 1,000,000 IMDb-format titles
into SQLite, PostgreSQL and two MongoDB data models and asks all of them the
same eight questions: point lookup, prefix search, joins, `GROUP BY`, window
functions, a self-join and a histogram. Every answer is checked against a
plain-Python oracle. Every query is timed with and without one shared set
of secondary indexes, and its plan is recorded. All 68 result sets
agreed with the oracle, but only after ties, collation and rounding were
pinned down explicitly. Live probes show the engines disagreeing on 12 of 14
small expressions. A selective index sped up a prefix search 61–658× on
every engine. Unselective indexes made SQLite 2–5× *slower*, while
PostgreSQL's bitmap scans stayed neutral. MongoDB's performance depended
mostly on the document model: the course's referenced design (`$lookup`)
took 13–25 s on whole-table aggregates that took 0.26–0.6 s with ratings
embedded and 0.06–0.17 s in PostgreSQL. Finally, a partitioned three-node
replica set lost 43% of the writes it had acknowledged with `w:1`, and none
with `w:majority`.

## 1. What I set out to do

The course carries one dataset, IMDb's titles and ratings, through a series
of engines. It starts in SQLite (chapters 1–9), moves to MongoDB (11–17) and
to a PostgreSQL server (15), then ends with replica sets and failover. Each
chapter shows one engine at a time, so its timings and plans are hard to
compare: the subsets, indexes and phrasing of each question differ. My goal
was to hold everything constant except the engine and measure the
differences. I asked four questions:

1. **Correctness.** Can one question be stated in SQLite SQL, PostgreSQL SQL
   and a MongoDB aggregation pipeline so that all three return *exactly* the
   same rows? Where do the semantics differ?
2. **Indexes and plans.** If every engine gets the same logical secondary
   indexes, which queries speed up, by how much, and why, as shown by each
   engine's own `EXPLAIN`?
3. **Data modeling.** In MongoDB, how much does it matter whether ratings
   are *referenced* (a separate collection joined with `$lookup`, as in the
   course) or *embedded* in each title? How much does the order of pipeline
   stages matter?
4. **Robustness.** What does a write concern actually promise? How many
   *acknowledged* writes does `w:1` lose when a primary is partitioned away,
   compared with `w:majority`?

## 2. How I did it

### 2.1 Data: a generator instead of a download

IMDb's datasets are licensed for personal, non-commercial use and may not be
republished, so a public repository cannot include them. ReelBench therefore
ships a seeded generator (`reelbench/synth.py`). It writes
`title.basics.tsv.gz` and `title.ratings.tsv.gz` with IMDb's exact column
names and conventions: tab separation, `\N` for missing values, and genres as
an alphabetical comma list. The distributions are imitations of the real
ones: weighted title types, genres and years (production grows exponentially
over time), Pareto-distributed vote counts (median ≈ 25 votes, a few titles
with millions), and ratings centred near 6. Titles deliberately include
accented words (*Café*, *Amélie*), CJK text (東京), lower-case starts
(*eXistence*) and punctuation (*'88:*), because those are where engines
disagree about ordering. The reader accepts real IMDb files without changes
(`python -m reelbench download`).

All measurements below use **1,000,000 generated titles** (seed 2026,
SHA-256 `b8f9bd71…`): 990,150 non-adult titles, 481,250 ratings and
1,692,787 title–genre pairs, of which 416,206 titles are movies. That is about
the size of IMDb's real movie subset.

### 2.2 One relational schema, two document models

The **relational schema**, shared by SQLite and PostgreSQL, has three
normalized tables: `titles`, `ratings` (primary key and foreign key
`title_id`), and `title_genres(title_id, genre)`. The last one replaces
IMDb's comma-separated `genres` column, so the table is in first normal form
and "movies in genre *X*" becomes an indexed equality lookup instead of a
substring search. Constraints follow chapters 5 and 7: `NOT NULL`, `CHECK`
(rating between 1 and 10, positive runtime, plausible year), foreign keys, and
SQLite `STRICT` tables so a string cannot be stored in an integer column.
In PostgreSQL every text column is declared `COLLATE "C"`. Section 4.4
explains why that matters.

**MongoDB** stores the same rows twice:

* *referenced* (the course's design): `titles` (with `genres` as an
  array) and `ratings`, sharing `_id`, joined with `$lookup`;
* *embedded*: `titles_embedded`, where each title carries its rating as a
  sub-document `rating: {average_rating, num_votes}`.

Missing values are left out of documents instead of being stored as `null`,
which is the usual document style. Every query therefore has to treat
"missing" and "null" the same way.

The **secondary index set** is the same logical set everywhere: title,
start year, genre, and vote count. In SQL these are `titles(primary_title)`,
`titles(start_year)`, `title_genres(genre, title_id)` and
`ratings(num_votes)`. In MongoDB they are `{primary_title: 1}`,
`{start_year: 1}`, the multikey `{genres: 1}` and `{num_votes: 1}`
(`{"rating.num_votes": 1}` when embedded). The *baseline* configuration has
primary keys only.

### 2.3 Eight questions, five implementations, one oracle

`reelbench/queries.py` defines eight questions, each chosen to exercise a
course topic:

| | Question | Exercises |
|---|---|---|
| Q1 | one title by id | primary key, round-trip cost |
| Q2 | most-voted movies whose title starts with a prefix | b-tree range scan, collation |
| Q3 | top-rated movies in a genre (≥ 1,000 votes) | junction table vs. multikey index, join order |
| Q4 | count, mean rating, votes per decade | `GROUP BY` / `$group` |
| Q5 | top-3 movies of each year 1990–99 | `DENSE_RANK()` / `$setWindowFields` |
| Q6 | movies per year, change, running total | `LAG`, windowed `SUM` / `$shift` |
| Q7 | most common genre pairs | self-join / double `$unwind` |
| Q8 | runtime histogram | `CASE` / `$bucket` |

Each question has a single SQL text that runs unchanged on SQLite and
PostgreSQL. It also has a referenced pipeline, an embedded pipeline and, for
Q3 and Q4, a third "ratings-first" pipeline that starts from the selective
`ratings` filter instead of `titles`. Every query ends with a **total**
`ORDER BY`: ties always fall back to the id, so result sets can be compared
row by row.

`reelbench/oracle.py` answers all eight questions in plain Python, directly
from the loaded records. This is the same "check SQL against a Python loop"
idea as the course's optimization chapter. A result counts as correct only
if it matches the oracle row for row, after normalizing driver types
(PostgreSQL `numeric` arrives as `Decimal`) and allowing a 10⁻⁹ relative
tolerance on averages.

### 2.4 Measurement

`python -m reelbench bench` runs this procedure for each configuration
(baseline, then indexed), each query, and each engine:

1. one warm-up run, checked against the oracle;
2. repeated runs until there are at least 5 timings and 1.5 s have passed
   (at most 40 runs); the median is reported;
3. one `EXPLAIN` (`EXPLAIN QUERY PLAN`, `EXPLAIN (ANALYZE, BUFFERS)`,
   `explain("executionStats")`), saved with the timing in `results/plans.md`.

Times are wall-clock times as a Python application sees them: driver,
loopback network, and building result objects. PostgreSQL runs with
`prepare_threshold=None`, so every execution is planned like an ad-hoc
query. Hardware and software: an AMD Ryzen 7
5700G (8 cores, 16 threads) with 64 GB RAM on Linux 7.0; Python 3.14;
SQLite 3.46.1 in-process; PostgreSQL 17.12 and MongoDB 8.0.40 in Docker on
the same host. During the run reported here, the 1-minute load average was
4.2–11.0, because one unrelated CPU-bound process held about three cores.
An earlier run under much heavier load (above 20) is archived in
`results/archive/`. Section 4.2 explains why it was discarded.

### 2.5 Side experiments

* **Semantics probes** (`reelbench/probe.py`) evaluate 14 tiny expressions,
  such as `7 / 2`, `round(2.5)`, `NULL = NULL` and `'Banana' < 'apple'`, on
  the live engines and record what each one actually returns.
* **Prefix predicates** (`reelbench/prefix.py`) write the same prefix filter
  in each engine's usual forms (`LIKE`, `GLOB`, `ILIKE`, anchored or
  case-insensitive `$regex`, an explicit range) and record from the plan
  whether the title index is used.
* **Failover** (`failover/`) runs a three-member MongoDB 8.0 replica set in
  Docker with a 2-second election timeout. A client co-located with the
  primary inserts numbered documents as fast as it can while the primary is
  cut off from the other two members for 8 s (`docker network disconnect`).
  After the partition heals, the ids that survived on the majority are
  compared with the ids the client was told were written. A second,
  replica-set-aware client measures how long writes were unavailable.

## 3. What I produced

Everything is in one public repository (MIT licence, about 3,200 lines of
Python including tests):

* **`reelbench/`**, a package with a command-line interface (`python -m reelbench …`):
  the generator, the TSV reader and IMDb downloader, transactional loaders
  (one SQLite transaction with the file swapped in at the end; PostgreSQL
  `COPY` inside one transaction; MongoDB bulk inserts), the query catalog,
  one adapter per engine with `run`, `explain` and `set_indexes`, the oracle,
  the comparison logic, the benchmark harness, the probes and the figure
  generator.
* **`app.py`**, a Streamlit dashboard (chapters 10 and 15). Pick a question,
  edit its parameters, read the SQL and both pipelines side by side, run it
  on any engines, and see the timings, an "agrees with first engine" check,
  the rows, and each plan. It can also switch the secondary indexes on and
  off, and it shows the saved benchmark, probes and failover results.
* **`failover/`**, the replica-set partition experiment (Docker Compose plus
  a driver script).
* **`tests/`**, 225 pytest cases. They check that the generator is
  deterministic and IMDb-shaped, that every placeholder has a parameter, and,
  for SQLite, PostgreSQL and all three MongoDB pipelines with and without
  indexes, that the answers equal the oracle's on the 8 default queries plus
  12 edge cases (accented, lower-case and punctuation prefixes; empty results;
  rare genres; `min_votes = 0`). They also check that constraints reject bad
  rows. GitHub Actions runs the suite against PostgreSQL and MongoDB service
  containers.
* **`results/`**, the measurements behind this paper: `bench.csv` (68
  query × engine × configuration measurements, each with its load average),
  `plans.md` (every plan), `semantics.md`, `prefix.md`, `failover.csv`,
  `sqlite_cache_256mb/`, the archived first run, and the figures.

## 4. Results

### 4.1 Correctness: every answer matched, once "the same query" was pinned down

All **68** benchmark result sets matched the oracle row for row: 8 questions
× 4 engines × 2 index configurations, plus the ratings-first pipelines for Q3
and Q4. So did the 225 tests, which add 12 edge-case parameter sets per
engine. Three design decisions made that possible, and the semantics probes
(Table 1) show why each was needed:

* **A total order.** Without the id tie-breaker, "top 20" and "top 3 per
  year" are not unique answers, and engines legitimately return different
  ties.
* **Pinned collation.** Like most installations, the PostgreSQL server
  defaults to the `en_US.UTF-8` collation, so `'Banana' < 'apple'` is *false* there and true in
  SQLite and MongoDB. Declaring the text columns `COLLATE "C"` made all three
  sort by code point.
* **No rounding inside the database.** MongoDB's `$round` rounds half to
  even (`round(0.125, 2)` → 0.12), while SQLite and PostgreSQL `numeric`
  round half away from zero (0.13). PostgreSQL rounds `float8` half to even
  but `numeric` half away from zero. Averages are therefore compared
  unrounded, with a tolerance.

Missing and null fields also had to be treated alike: `{$ne: null}`
excludes both, and `$first` of an empty `$lookup` array yields a missing
field, which the comparator reads as SQL `NULL`.

**Table 1.** Semantics probes, as returned by the live engines (selected rows of `results/semantics.md`).
{: .tcap }

| Expression | SQLite | PostgreSQL | MongoDB |
|---|---|---|---|
| `7 / 2` | 3 | 3 | 3.5 |
| `1 / 0` | NULL | error | error |
| `round(2.5)` | 3.0 | 3 (`numeric`), 2 (`float8`) | 2.0 |
| `round(0.125, 2)` | 0.13 | 0.13 | 0.12 |
| `NULL = NULL` | NULL | NULL | true |
| NULLs in an ascending sort | first | last | first |
| `SUM` over zero rows | one NULL row | one NULL row | no document |
| `'ABC' LIKE 'abc'` | true | false | false (regex) |
| `'Banana' < 'apple'` | true | false (en_US) | true |
| `'1' > 9` | true | false | true |
| `9223372036854775807 + 1` | 9.22e18 (float) | error | 9.22e18 (float) |

### 4.2 Indexes help only selective filters, and how rows are fetched matters

![Median latency heatmap](../results/latency.png)

*Figure 1. Median latency (ms) of each question on each engine, with
primary keys only (left) and with the shared secondary indexes (right).*

![Index speed-up heatmap](../results/speedup.png)

*Figure 2. Baseline time ÷ indexed time. "same plan" marks cells where the
indexed plan used no secondary index.*

**Selective filters: large, uniform gains.** The prefix search (Q2)
matches 219 of 990,150 titles. On every engine its plan switched from a full
scan to a b-tree range scan, making it **61× (PostgreSQL), 145× (MongoDB
referenced), 452× (MongoDB embedded) and 658× (SQLite)** faster: 0.14–1.6 ms
instead of 26–426 ms. The point lookup (Q1) always used the primary key.
Its times show the cost of each architecture instead: **6–10 µs**
in-process in SQLite, versus 0.2–1.0 ms for a loopback round trip to
PostgreSQL or MongoDB.

**Unselective filters: SQLite got slower.** Q4–Q8 keep movies with at least
100 votes, which is 124,816 of 481,250 ratings (26%). Given an index on
`num_votes`, SQLite's planner switched from scanning `titles` in key order
to scanning the vote index and probing `titles` in *random* order. Its time
rose **2.0–5.0×** (Q4: 194 → 967 ms). The default SQLite page cache is only
2 MB. Rerunning with a 256 MB cache (`SQLITE_CACHE_MB=256`,
`results/sqlite_cache_256mb/`) cut the indexed times by 40–66% (Q4:
967 → 328 ms), but they were still 1.2–1.9× slower than without the index.
So random I/O against a small cache explains about half of the penalty, and
the plan choice explains the rest. PostgreSQL used the same index through a
*bitmap* heap scan, which sorts row locations into physical order before
reading them, and fed a hash join. Its speed-up stayed between 0.9× and
1.6×. MongoDB's multi-planner also picked weak indexes, for example an
`IXSCAN` on `start_year` for `start_year != null`, a filter that matches 97%
of titles. With everything in its cache, the effect was about neutral
(0.9–1.3×). The embedded model benefited where the filter was
selective: Q3 (one genre) and Q5 (one decade) ran 3.1× and 4.0× faster.

**Measure the machine, too.** The first full run overlapped another job
that pushed the load average above 20. In that run, PostgreSQL's Q6 took
178 ms with indexes against 62 ms without, which looked like an index
penalty. In the clean rerun the same plan took 59 ms. The slowdown came from
the machine, not from the index. That run is archived, and the harness now
records the load average next to every measurement.

### 4.3 The document model decides MongoDB's performance

![MongoDB models](../results/models.png)

*Figure 3. MongoDB with ratings referenced (`$lookup`), embedded, and
referenced with the pipeline reordered to start from `ratings`.*

The referenced design used in the course's MongoDB chapters is the slowest
configuration in the study. Every question that aggregates over all movies
took **13–25 s** (Q4, Q6–Q8). The same questions took **0.26–0.6 s**
with ratings embedded (22–94× faster) and **0.06–0.17 s** in PostgreSQL.
The cause is mechanical. `$lookup` runs one indexed lookup into `ratings` for
*each* document that reaches it, whereas PostgreSQL builds one hash table and
probes it. In Q4, 403,738 movies reach the `$lookup`, at about 59 µs each.

Because a pipeline runs its stages in the order written, it is a
hand-written query plan. Starting Q4 from `ratings` (filter on votes, then
look up the title) sends only 124,816 documents through `$lookup`, and the
query ran **2.7× faster** (8.9 s). The same rewrite made Q3 **1.4–1.6×
slower**, because there the genre filter on `titles` is the more selective
side: 29,991 Horror movies against 44,303 ratings with ≥ 1,000 votes. In all
four cases the time per document entering `$lookup` was 59–72 µs, so the
right order is simply the side with fewer documents. A SQL planner makes
that estimate from `ANALYZE` statistics; with a pipeline, the developer has
to know it.

### 4.4 The way a predicate is written decides whether an index is used

**Table 2.** One prefix filter written several ways; every engine has a
b-tree on `primary_title` (from `results/prefix.md`).
{: .tcap }

| Engine | Predicate | Access path | ms |
|---|---|---|---|
| SQLite | `LIKE 'The Last Sam%'` | full table scan | 61.7 |
| SQLite | `GLOB 'The Last Sam*'` or a range | index range | 0.13–0.14 |
| PostgreSQL | `LIKE 'The Last Sam%'` on a `C` column | index scan | 0.35 |
| PostgreSQL | `ILIKE 'The Last Sam%'` | parallel seq scan | 57.7 |
| PostgreSQL | range compared `COLLATE "en_US.utf8"` | parallel seq scan | 49.6 |
| MongoDB | `{$regex: '^The Last Sam'}` | IXSCAN, 220 keys | 0.97 |
| MongoDB | same regex with `$options: 'i'` | IXSCAN, all 990,150 keys | 595 |
| MongoDB | unanchored `{$regex: 'Last Sam'}` | IXSCAN, all 990,150 keys | 598 |

SQLite's `LIKE` ignores ASCII case, so a case-sensitive index cannot serve
it. `GLOB` is case-sensitive, and SQLite turns it into a range. An index
serves only comparisons made in its own collation. Collation also changes
the *answer*: in PostgreSQL the range `['a', 'b')` matches **4,103** titles
in byte order but **124,412** under en_US (for example *A Train in Tokyo*),
because en_US treats case only as a tie-breaker.

### 4.5 `w:1` acknowledges writes that are later rolled back

![Failover](../results/failover.png)

*Figure 4. Writes acknowledged to a client of the isolated primary, and how
many of them were gone after the partition healed (3 trials per write
concern).*

**Table 3.** Failover trials (`results/failover.csv`).
{: .tcap }

| | `w:1` | `w:majority` |
|---|---|---|
| writes acknowledged (3 trials) | 24,823 | 1,276 |
| acknowledged, then lost | **10,593 (39–49% per trial)** | **0** |
| new primary elected after | 2.1–2.3 s | 2.1–2.3 s |
| isolated primary kept acknowledging for | 2.0–2.1 s | ≤ 0.1 s |
| rollback file written on the old primary | every trial | every trial |
| longest write gap of a second, replica-set-aware `w:majority` client | 3.0–6.6 s | 3.0 s |

With `w:1`, the cut-off primary kept acknowledging inserts for about
**2 seconds**, until it noticed it had lost the majority and stepped down.
Meanwhile `m3` had been elected. When the partition healed, the old primary
rolled back everything the majority had never seen and wrote it to
`/data/db/rollback`. **Between 39% and 49% of the writes the client had been
told succeeded were gone**: 10,593 in all. With `w:majority`, no
acknowledged write was lost, but the old primary still rolled back writes
(one rollback file per trial). These were writes the client had been told
had *failed* (`WriteConcernFailed`). The majority setting therefore does not
prevent rollback; it prevents acknowledging a write that will be rolled
back. It has a cost: a single sequential client got about 20× fewer writes
acknowledged in the same 15 s, because each acknowledgement waits for
replication. In a pilot run with the driver's default settings, the
replica-set-aware client's longest gap equalled the whole 8-second
partition. That is consistent with a request waiting, with no socket timeout,
on a connection to the isolated node. With `socketTimeoutMS=1500` and
`heartbeatFrequencyMS=500`, the gap fell to 3.0–6.6 s.

## 5. How to use it

```bash
git clone https://github.com/MarcoDotIO/reelbench && cd reelbench
python -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt
docker compose -p reelbench up -d --wait          # PostgreSQL 17 + MongoDB 8.0, localhost only
python -m reelbench generate --titles 1000000     # deterministic synthetic data
python -m reelbench load                          # SQLite, PostgreSQL, both MongoDB models
python -m reelbench check --source data/synthetic # every engine vs. the oracle
streamlit run app.py                              # the dashboard
```

`python -m reelbench show q5_rank_by_year` prints a question's SQL and its
pipelines. `explain q3_genre_top` prints every engine's plan, and
`--params '{"genre": "Western"}'` changes the inputs. `bench`, `probe`,
`prefix`, `report` and `python failover/experiment.py` regenerate everything
in `results/`. `download` plus `load --source data/imdb` runs the same
pipeline on IMDb's real files. `pytest` runs the test suite.

## 6. What I learned

1. **An index is a bet on selectivity, and engines lose it in different
   ways.** The same four indexes made a prefix search hundreds of times
   faster everywhere. The vote-count index, used for a filter that keeps
   26% of the rows, made SQLite 2–5× slower, because the planner switched to
   random-order lookups through a 2 MB cache. PostgreSQL avoided the trap
   with a bitmap scan. Before this project, I would have added indexes and
   assumed they help. Now I read the plan and check what fraction of the
   table the filter keeps.
2. **In MongoDB, the schema *is* the join strategy.** `$lookup` is a nested
   loop that runs once per document, at about 60 µs each here. A relational
   planner builds one hash table instead. Embedding the rating moved the
   join to write time and made MongoDB competitive. The course's referenced
   design is the right way to *learn* `$lookup`, but not a model for
   analytics.
3. **A pipeline is a query plan you write by hand.** Reordering one pipeline
   made it 2.7× faster, and the same reordering made another 1.5× slower.
   The deciding number, how many documents reach the join, is exactly what
   `ANALYZE` gives a SQL planner and what a pipeline author must work out.
4. **"The same query" is a strong claim.** NULL ordering, half-even versus
   half-away rounding, integer division, `NULL = NULL`, empty-set
   aggregates, overflow and collation all differ (Table 1). Getting
   identical answers took explicit tie-breakers, `COLLATE "C"`, no in-engine
   rounding, and missing-means-null handling. A Python oracle turned each of
   these from a debugging session into a failing test.
5. **Collation is a correctness setting, not just a sort-order preference.**
   It decided whether an index could be used (Table 2) and which rows a range
   matched: 4,103 versus 124,412 rows for the same predicate.
6. **"Acknowledged" is not "durable."** I knew from lecture that `w:1` can
   lose writes. Watching 43% of acknowledged writes disappear in a rollback,
   while the application had been told they were saved, made the reason for
   `w:majority` concrete, along with its cost (about 20× lower single-client
   throughput) and the role of client timeouts.
7. **Benchmarks need a quiet machine, or at least a record of how busy it
   was.** My first run showed PostgreSQL "slowing down" with indexes. The
   cause was another job on the machine. Pairing every timing with its plan
   and the load average is what exposed it.

## 7. Limitations

* **Synthetic data.** The distributions imitate IMDb's but are not IMDb's.
  Absolute times would change on real data; the *mechanisms* (which plan is
  chosen, what an index can serve, what `$lookup` costs per document) would
  not. The loader runs unchanged on the real files.
* **One machine, warm caches, one client.** Each query ran alone, after a
  warm-up, from one Python client over loopback. This measures latency, not
  throughput under concurrency. The servers ran in Docker on the same host
  with mostly default settings (PostgreSQL `shared_buffers` 512 MB, MongoDB
  cache 1 GB). Both datasets fit in memory, so disk I/O is not tested.
* **SQLite is in-process.** It pays no network or serialization cost. That
  is part of what an embedded database *is*, but it favours SQLite on tiny
  queries such as Q1.
* **Same indexes, not best indexes.** Every engine got the same four logical
  indexes. A tuned deployment would add composite or covering indexes for
  each engine (for example `{genres: 1, "rating.num_votes": -1}` in MongoDB),
  and the gaps would shrink.
* **Failover runs are short and few.** Three trials per write concern, with
  one partition shape (primary isolated from both secondaries) and one
  workload (single-document inserts). The exact counts depend on throughput
  and timeouts; the zero-versus-thousands contrast is the result.

## References {: #references }

1. G. S. DeLozier, *Advanced Database System Design* course materials, Kent
   State University, 2026. <https://kentcs.github.io/advanced-database/>
2. IMDb Non-Commercial Datasets. <https://developer.imdb.com/non-commercial-datasets/>
3. SQLite: *The SQLite Query Optimizer Overview* (LIKE/GLOB optimization) and
   *EXPLAIN QUERY PLAN*. <https://sqlite.org/optoverview.html>
4. PostgreSQL 17 documentation: *Collation Support*, *Operator Classes*
   (`text_pattern_ops`), *Window Functions*, *Using EXPLAIN*.
   <https://www.postgresql.org/docs/17/>
5. MongoDB 8.0 manual: *Write Concern*, *Rollbacks During Replica Set
   Failover*, *Replica Set Elections*, `$lookup`, `$setWindowFields`,
   `$round`, *Explain Results*. <https://www.mongodb.com/docs/manual/>
