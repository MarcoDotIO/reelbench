"""How a prefix search is written decides whether the title index is used.

Every engine has a b-tree on ``primary_title`` (the "indexed" configuration).
This experiment states the same prefix filter in the usual ways each engine
accepts and records, from the live plans, how many rows match and whether
the plan reads a narrow range of the index or the whole table.

It also shows that collation changes the answer, not only the speed: the
same range predicate under en_US collation matches different rows than under
byte-order ("C") collation.
"""
import re
import statistics
import time

from . import config
from .engines import MongoEngine, PostgresEngine, SQLiteEngine

PREFIX = "The Last Sam"
LO, HI = PREFIX, PREFIX[:-1] + chr(ord(PREFIX[-1]) + 1)
LOCALE = 'COLLATE "en_US.utf8"'

SQLITE_CASES = [
    ("LIKE 'The Last Sam%'", "primary_title LIKE ?", (PREFIX + "%",)),
    ("GLOB 'The Last Sam*'", "primary_title GLOB ?", (PREFIX + "*",)),
    ("range >= lo AND < hi", "primary_title >= ? AND primary_title < ?", (LO, HI)),
]
POSTGRES_CASES = [
    ("LIKE 'The Last Sam%' (C column)", "primary_title LIKE %s", (PREFIX + "%",)),
    ("ILIKE 'The Last Sam%'", "primary_title ILIKE %s", (PREFIX + "%",)),
    (f"LIKE under {LOCALE}", f"primary_title {LOCALE} LIKE %s", (PREFIX + "%",)),
    ("range >= lo AND < hi (C column)", "primary_title >= %s AND primary_title < %s", (LO, HI)),
    (f"range under {LOCALE}", f"primary_title {LOCALE} >= %s AND primary_title {LOCALE} < %s",
     (LO, HI)),
]
MONGO_CASES = [
    ("{$regex: '^The Last Sam'}", {"primary_title": {"$regex": "^" + PREFIX}}),
    ("{$regex: '^The Last Sam', $options: 'i'}",
     {"primary_title": {"$regex": "^" + PREFIX, "$options": "i"}}),
    ("{$regex: 'Last Sam'} (unanchored)", {"primary_title": {"$regex": PREFIX[4:]}}),
    ("range {$gte: lo, $lt: hi}", {"primary_title": {"$gte": LO, "$lt": HI}}),
]
# Collation changes which rows a range matches. In byte order every upper-case
# letter sorts before every lower-case one, so ['a', 'b') holds only titles that
# start with a lower-case "a". Under en_US case is a tie-breaker, so the same
# range also holds every title that starts with "A".
COLLATION_CHECK = ("a", "b")


def _median_ms(fn, runs=7):
    times = []
    for _ in range(runs):
        started = time.perf_counter()
        fn()
        times.append((time.perf_counter() - started) * 1000)
    return round(statistics.median(times), 2)


def run():
    rows = []
    sqlite = SQLiteEngine()
    postgres = PostgresEngine()
    mongo = MongoEngine("ref")
    try:
        for engine in (sqlite, postgres, mongo):
            engine.set_indexes(True)
        db = sqlite.connection
        for label, predicate, args in SQLITE_CASES:
            sql = f"SELECT title_id, start_year FROM titles WHERE {predicate}"
            plan = " / ".join(r[3] for r in db.execute("EXPLAIN QUERY PLAN " + sql, args))
            count = len(db.execute(sql, args).fetchall())
            rows.append({"engine": "SQLite", "predicate": label, "matches": count,
                         "access path": plan,
                         "median_ms": _median_ms(lambda: db.execute(sql, args).fetchall())})
        pg = postgres.connection
        for label, predicate, args in POSTGRES_CASES:
            sql = f"SELECT title_id, start_year FROM titles WHERE {predicate}"
            plan_rows = pg.execute("EXPLAIN " + sql, args).fetchall()
            plan = " / ".join(
                re.sub(r"\s+\(cost=[^)]*\)", "", r["QUERY PLAN"]).strip().lstrip("-> ")
                for r in plan_rows if "Scan" in r["QUERY PLAN"])
            count = len(pg.execute(sql, args).fetchall())
            rows.append({"engine": "PostgreSQL", "predicate": label, "matches": count,
                         "access path": plan,
                         "median_ms": _median_ms(lambda: pg.execute(sql, args).fetchall())})
        titles = mongo.db.titles
        projection = {"_id": 1, "start_year": 1}
        for label, query in MONGO_CASES:
            stats = titles.find(query, projection).explain()["executionStats"]
            stages = []
            node = stats["executionStages"]
            while node:
                stages.append(node["stage"] + (f" {node['indexName']}" if "indexName" in node
                                               else ""))
                node = node.get("inputStage")
            plan = (" <- ".join(stages) + f" (keys examined {stats['totalKeysExamined']:,}, "
                    f"docs examined {stats['totalDocsExamined']:,})")
            count = stats["nReturned"]
            rows.append({"engine": "MongoDB", "predicate": label, "matches": count,
                         "access path": plan,
                         "median_ms": _median_ms(lambda: list(titles.find(query, projection)))})
        lo, hi = COLLATION_CHECK
        c_count = pg.execute("SELECT count(*) AS n FROM titles WHERE primary_title >= %s "
                             "AND primary_title < %s", (lo, hi)).fetchone()["n"]
        locale_count = pg.execute(
            f"SELECT count(*) AS n FROM titles WHERE primary_title {LOCALE} >= %s "
            f"AND primary_title {LOCALE} < %s", (lo, hi)).fetchone()["n"]
        sample = pg.execute(
            f"SELECT primary_title FROM titles WHERE primary_title {LOCALE} >= %s "
            f"AND primary_title {LOCALE} < %s AND primary_title NOT LIKE 'a%%' "
            "ORDER BY title_id LIMIT 3", (lo, hi)).fetchall()
        collation = {"range": f"['{lo}', '{hi}')", "C": c_count, "en_US": locale_count,
                     "only_under_en_US": [r["primary_title"] for r in sample]}
    finally:
        for engine in (sqlite, postgres, mongo):
            engine.close()
    return rows, collation


def write(rows, collation, results_dir=None):
    results_dir = results_dir or config.RESULTS_DIR
    lines = ["# Prefix predicates and index use", "",
             f"Prefix `{PREFIX}`; every engine has a b-tree index on `primary_title`. "
             "Plans and match counts come from the live engines.", "",
             "| Engine | Predicate | Matches | Access path | Median ms |", "|---|---|---|---|---|"]
    for row in rows:
        cells = [row["engine"], f"`{row['predicate']}`", f"{row['matches']:,}",
                 row["access path"], str(row["median_ms"])]
        lines.append("| " + " | ".join(c.replace("|", "\\|") for c in cells) + " |")
    lines += ["", "## Collation changes the answer",
              "", f"PostgreSQL range {collation['range']} on `primary_title`: "
              f"**{collation['C']:,}** rows in byte order (C) versus **{collation['en_US']:,}** "
              f"under en_US.utf8. Examples matched only under en_US: "
              + ", ".join(f"`{t}`" for t in collation["only_under_en_US"]) + "."]
    (results_dir / "prefix.md").write_text("\n".join(lines) + "\n")
    return results_dir / "prefix.md"
