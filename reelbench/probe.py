"""Semantics probes: tiny expressions on which the three engines disagree.

Each probe is run live against every engine and the actual answers are
recorded, so the table in the paper comes from real behaviour, not from
documentation. These differences are why the catalog queries add explicit
tie-breakers, pin collations and avoid rounding inside the database.
"""
import csv
import sqlite3
from dataclasses import dataclass
from decimal import Decimal

import psycopg
from bson.int64 import Int64
from pymongo import MongoClient
from pymongo.errors import PyMongoError

from . import config


def _one(expression):
    """Evaluate a MongoDB expression on a single empty document."""
    return [{"$documents": [{}]}, {"$project": {"_id": 0, "v": expression}}]


@dataclass(frozen=True)
class Probe:
    name: str
    sqlite: str
    postgres: str
    mongo: list
    lesson: str


PROBES = [
    Probe("7 / 2", "SELECT 7 / 2", "SELECT 7 / 2", _one({"$divide": [7, 2]}),
          "SQL divides integers as integers; $divide always returns a fraction."),
    Probe("1 / 0", "SELECT 1 / 0", "SELECT 1 / 0", _one({"$divide": [1, 0]}),
          "SQLite returns NULL where the others raise an error."),
    Probe("round(2.5)", "SELECT round(2.5)", "SELECT round(2.5)", _one({"$round": [2.5, 0]}),
          "MongoDB rounds half to even; SQL rounds half away from zero."),
    Probe("round(2.5) as double precision", "SELECT round(CAST(2.5 AS REAL))",
          "SELECT round(CAST(2.5 AS double precision))", _one({"$round": [2.5, 0]}),
          "PostgreSQL rounds float8 and numeric differently."),
    Probe("round(0.125, 2)", "SELECT round(0.125, 2)", "SELECT round(0.125, 2)",
          _one({"$round": [0.125, 2]}),
          "0.125 is exact in binary, so the tie rule alone decides the answer."),
    Probe("NULL = NULL", "SELECT NULL = NULL", "SELECT NULL = NULL",
          _one({"$eq": [None, None]}),
          "SQL's three-valued logic says unknown; MongoDB treats null as a value."),
    Probe("NULLs in ascending sort",
          "SELECT CASE WHEN column1 IS NULL THEN 'first' ELSE 'last' END "
          "FROM (VALUES (1), (NULL)) ORDER BY column1 LIMIT 1",
          "SELECT CASE WHEN x IS NULL THEN 'first' ELSE 'last' END "
          "FROM (VALUES (1), (NULL)) AS v(x) ORDER BY x LIMIT 1",
          [{"$documents": [{"x": 1}, {"x": None}]}, {"$sort": {"x": 1}}, {"$limit": 1},
           {"$project": {"_id": 0, "v": {"$cond": [{"$eq": ["$x", None]}, "first", "last"]}}}],
          "PostgreSQL puts NULLs last by default; SQLite and MongoDB put them first."),
    Probe("SUM over zero rows", "SELECT sum(x) FROM (SELECT 1 AS x WHERE 0)",
          "SELECT sum(x) FROM (SELECT 1 AS x WHERE false) AS s",
          [{"$documents": []}, {"$group": {"_id": None, "v": {"$sum": "$x"}}}],
          "SQL returns one NULL row; a $group over nothing returns no document."),
    Probe("'ABC' LIKE 'abc'", "SELECT 'ABC' LIKE 'abc'", "SELECT 'ABC' LIKE 'abc'",
          _one({"$regexMatch": {"input": "ABC", "regex": "^abc$"}}),
          "SQLite's LIKE ignores ASCII case, which also stops it using a plain index."),
    Probe("'Banana' < 'apple'", "SELECT 'Banana' < 'apple'", "SELECT 'Banana' < 'apple'",
          _one({"$lt": ["Banana", "apple"]}),
          "Byte order puts upper case first; a locale collation (en_US) does not."),
    Probe("'Banana' < 'apple' COLLATE \"C\"", "SELECT 'Banana' < 'apple'",
          "SELECT 'Banana' < 'apple' COLLATE \"C\"", _one({"$lt": ["Banana", "apple"]}),
          "Pinning the C collation makes PostgreSQL agree with the others."),
    Probe("'1' > 9 (text vs. number)", "SELECT '1' > 9", "SELECT '1' > 9",
          _one({"$gt": ["1", 9]}),
          "SQLite and MongoDB rank all text above all numbers; PostgreSQL casts the text."),
    Probe("bigint max + 1", "SELECT 9223372036854775807 + 1",
          "SELECT 9223372036854775807 + 1", _one({"$add": [Int64(2**63 - 1), 1]}),
          "Overflow: SQLite and MongoDB silently switch to floating point; PostgreSQL raises an error."),
    Probe("upper('straße')", "SELECT upper('straße')", "SELECT upper('straße')",
          _one({"$toUpper": "straße"}),
          "All three agree here: none applies full Unicode case mapping (ß -> SS)."),
]


def _show(value):
    if value is None:
        return "NULL"
    if isinstance(value, Decimal):
        return f"{value} (numeric)"
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, float):
        return f"{value!r} (float)"
    return repr(value) if isinstance(value, str) else str(value)


def run_probes(probes=PROBES):
    rows = []
    sqlite = sqlite3.connect(":memory:")
    try:
        with psycopg.connect(config.DATABASE_URL, autocommit=True) as pg, \
                MongoClient(config.MONGODB_URI, serverSelectionTimeoutMS=5000) as mongo:
            pg_collation = pg.execute(
                "SELECT datcollate FROM pg_database WHERE datname = current_database()"
            ).fetchone()[0]
            db = mongo[config.MONGODB_DATABASE]
            for probe in probes:
                row = {"probe": probe.name, "lesson": probe.lesson}
                try:
                    row["sqlite"] = _show(sqlite.execute(probe.sqlite).fetchone()[0])
                except sqlite3.Error as error:
                    row["sqlite"] = f"error: {type(error).__name__}"
                try:
                    row["postgres"] = _show(pg.execute(probe.postgres).fetchone()[0])
                except psycopg.Error as error:
                    row["postgres"] = f"error: {type(error).__name__}"
                try:
                    docs = list(db.aggregate(probe.mongo))
                    row["mongodb"] = _show(docs[0]["v"]) if docs else "(no document)"
                except PyMongoError as error:
                    name = getattr(error, "details", {}) or {}
                    row["mongodb"] = f"error: {name.get('codeName', type(error).__name__)}"
                rows.append(row)
    finally:
        sqlite.close()
    return rows, pg_collation


def write_probes(rows, collation, results_dir=None):
    results_dir = results_dir or config.RESULTS_DIR
    results_dir.mkdir(parents=True, exist_ok=True)
    with (results_dir / "semantics.csv").open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["probe", "sqlite", "postgres", "mongodb",
                                                    "lesson"])
        writer.writeheader()
        writer.writerows(rows)
    lines = ["# Semantics probes", "",
             f"PostgreSQL database collation during this run: `{collation}`.", "",
             "| Expression | SQLite | PostgreSQL | MongoDB | Why it matters |",
             "|---|---|---|---|---|"]
    for row in rows:
        cells = [row["probe"], row["sqlite"], row["postgres"], row["mongodb"], row["lesson"]]
        lines.append("| " + " | ".join(c.replace("|", "\\|") for c in cells) + " |")
    (results_dir / "semantics.md").write_text("\n".join(lines) + "\n")
