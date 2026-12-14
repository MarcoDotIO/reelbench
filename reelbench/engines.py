"""One small adapter per engine with the same four operations:

``run(query, params)``      execute and return a list of dicts
``explain(query, params)``  return a Plan (readable text + index/scan summary)
``set_indexes(enabled)``    create or drop the shared secondary indexes
``most_voted_title()``      a stable default id for the point-lookup query

The adapters hold one connection each and never change data except indexes.
"""
import json
import os
import re
import sqlite3
from dataclasses import dataclass, field

import psycopg
from psycopg.rows import dict_row
from pymongo import MongoClient

from . import config
from .schema import MONGO_EMBED_INDEXES, MONGO_REF_INDEXES, SQL_INDEXES

_PARAM = re.compile(r"(?<![:\w]):([A-Za-z_]\w*)")
_SCHEMA_NAME = re.compile(r"^[a-z_][a-z0-9_]*$")


@dataclass
class Plan:
    text: str
    indexes: list[str] = field(default_factory=list)   # index names the plan uses
    full_scans: list[str] = field(default_factory=list)  # tables/collections read in full
    raw: object = None

    @property
    def uses_secondary_index(self):
        return any(not _is_primary(name) for name in self.indexes)


def _is_primary(index_name):
    return (index_name == "_id_" or index_name.startswith("sqlite_autoindex")
            or index_name.endswith("_pkey"))


# ===================================================================== SQLite

# Aliases used in the catalog's SQL, so plan summaries can name real tables
# (and ignore scans of CTEs such as "ranked").
_SQL_TABLE_ALIASES = {"t": "titles", "r": "ratings", "g": "title_genres",
                      "g1": "title_genres", "g2": "title_genres"}

class SQLiteEngine:
    name = "sqlite"

    def __init__(self, path=None):
        path = path or config.SQLITE_PATH
        self.connection = sqlite3.connect(f"file:{path}?mode=rw", uri=True,
                                          check_same_thread=False)
        self.connection.row_factory = sqlite3.Row
        # SQLite's default page cache is only 2 MB. SQLITE_CACHE_MB enlarges it,
        # which matters for plans that visit rows in random order.
        if os.environ.get("SQLITE_CACHE_MB"):
            megabytes = int(os.environ["SQLITE_CACHE_MB"])
            self.connection.execute(f"PRAGMA cache_size = -{megabytes * 1024}")

    def run(self, query, params):
        return [dict(row) for row in self.connection.execute(query.sql, params)]

    def explain(self, query, params):
        rows = self.connection.execute("EXPLAIN QUERY PLAN " + query.sql, params).fetchall()
        depth, lines, indexes, scans = {0: -1}, [], [], []
        for node_id, parent, _unused, detail in rows:
            depth[node_id] = depth.get(parent, -1) + 1
            lines.append("  " * depth[node_id] + detail)
            indexes += re.findall(r"USING (?:COVERING )?INDEX (\w+)", detail)
            if "PRIMARY KEY" in detail:
                indexes.append("sqlite_autoindex (primary key)")
            match = re.match(r"SCAN (\w+)", detail)
            if match and match.group(1) in _SQL_TABLE_ALIASES and "INDEX" not in detail:
                scans.append(_SQL_TABLE_ALIASES[match.group(1)])
        return Plan("\n".join(lines), indexes, scans, [tuple(r) for r in rows])

    def set_indexes(self, enabled):
        with self.connection:
            for name, create in SQL_INDEXES.items():
                self.connection.execute(f"DROP INDEX IF EXISTS {name}")
                if enabled:
                    self.connection.execute(create)
        self.connection.execute("ANALYZE")

    def most_voted_title(self):
        row = self.connection.execute(
            "SELECT title_id FROM ratings ORDER BY num_votes DESC, title_id LIMIT 1").fetchone()
        return row[0] if row else None

    def close(self):
        self.connection.close()


# ================================================================= PostgreSQL

def to_psycopg(sql_text):
    """':name' placeholders -> '%(name)s' (psycopg's named style)."""
    return _PARAM.sub(r"%(\1)s", sql_text)


class PostgresEngine:
    name = "postgres"

    def __init__(self, url=None, schema=None):
        schema = schema or config.PG_SCHEMA
        if not _SCHEMA_NAME.match(schema):
            raise ValueError(f"unsafe schema name {schema!r}")
        # prepare_threshold=None: every execution is planned afresh, like an
        # ad-hoc query, rather than switching to a cached generic plan.
        self.connection = psycopg.connect(
            url or config.DATABASE_URL, autocommit=True, row_factory=dict_row,
            prepare_threshold=None, options=f"-c search_path={schema}")

    def run(self, query, params):
        return self.connection.execute(to_psycopg(query.sql), params).fetchall()

    def explain(self, query, params):
        # Client-side binding so EXPLAIN sees literal values, like an ad-hoc query.
        with psycopg.ClientCursor(self.connection) as cursor:
            cursor.execute("EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) " + to_psycopg(query.sql),
                           params)
            document = cursor.fetchone()
        document = document["QUERY PLAN"] if isinstance(document, dict) else document[0]
        if isinstance(document, str):
            document = json.loads(document)
        top = document[0]
        lines, indexes, scans = [], [], []

        def walk(node, depth):
            label = node["Node Type"]
            if "Relation Name" in node:
                label += f" on {node['Relation Name']}"
            if "Index Name" in node:
                label += f" using {node['Index Name']}"
                indexes.append(node["Index Name"])
            if node["Node Type"] == "Seq Scan":
                scans.append(node["Relation Name"])
            rows = node.get("Actual Rows")
            loops = node.get("Actual Loops")
            took = node.get("Actual Total Time")
            label += f"  (rows={rows} loops={loops} time={took} ms)"
            lines.append("  " * depth + label)
            for child in node.get("Plans", []):
                walk(child, depth + 1)

        walk(top["Plan"], 0)
        lines.append(f"Planning {top.get('Planning Time')} ms, "
                     f"execution {top.get('Execution Time')} ms")
        return Plan("\n".join(lines), indexes, scans, document)

    def set_indexes(self, enabled):
        for name, create in SQL_INDEXES.items():
            self.connection.execute(f"DROP INDEX IF EXISTS {name}")
            if enabled:
                self.connection.execute(create)
        self.connection.execute("ANALYZE titles, ratings, title_genres")

    def most_voted_title(self):
        row = self.connection.execute(
            "SELECT title_id FROM ratings ORDER BY num_votes DESC, title_id LIMIT 1").fetchone()
        return row["title_id"] if row else None

    def close(self):
        self.connection.close()


# ==================================================================== MongoDB

class MongoEngine:
    """model: 'ref' ($lookup between titles and ratings), 'embed' (rating inside
    the title) or 'ref_alt' (referenced model, pipeline driven from ratings)."""

    def __init__(self, model, uri=None, database=None):
        if model not in ("ref", "embed", "ref_alt"):
            raise ValueError(model)
        self.model = model
        self.name = f"mongo_{model}"
        self.client = MongoClient(uri or config.MONGODB_URI, serverSelectionTimeoutMS=5000)
        self.db = self.client[database or config.MONGODB_DATABASE]

    def supports(self, query):
        return self.model != "ref_alt" or query.has_alt

    def run(self, query, params):
        collection, pipeline = query.pipeline(params, self.model)
        return list(self.db[collection].aggregate(pipeline, allowDiskUse=True))

    def explain(self, query, params):
        collection, pipeline = query.pipeline(params, self.model)
        report = self.db.command({
            "explain": {"aggregate": collection, "pipeline": pipeline, "cursor": {}},
            "verbosity": "executionStats",
        })
        return summarize_mongo_explain(report, collection, pipeline)

    def set_indexes(self, enabled):
        specs = MONGO_EMBED_INDEXES if self.model == "embed" else MONGO_REF_INDEXES
        for collection, indexes in specs.items():
            existing = self.db[collection].index_information()
            for name, keys in indexes:
                if name in existing:
                    self.db[collection].drop_index(name)
                if enabled:
                    self.db[collection].create_index(keys, name=name)

    def most_voted_title(self):
        if self.model == "embed":
            cursor = self.db.titles_embedded.find({"rating": {"$exists": True}}, {"_id": 1})
            cursor = cursor.sort([("rating.num_votes", -1), ("_id", 1)])
        else:
            cursor = self.db.ratings.find({}, {"_id": 1}).sort([("num_votes", -1), ("_id", 1)])
        for doc in cursor.limit(1):
            return doc["_id"]
        return None

    def close(self):
        self.client.close()


_SKIP = {"rejectedPlans", "allPlansExecution", "parsedQuery", "command", "serverInfo",
         "serverParameters"}
_CHILDREN = ("inputStage", "inputStages", "outerStage", "innerStage", "thenStage",
             "elseStage", "queryPlan")


def _plan_tree(node, depth, lines, indexes, scans, collection):
    if not isinstance(node, dict):
        return
    if isinstance(node.get("stage"), str):
        label = node["stage"]
        if "indexName" in node:
            label += f" {node['indexName']}"
            indexes.append(node["indexName"])
        if node.get("strategy"):
            label += f" [{node['strategy']}]"
        if node.get("foreignCollection"):
            label += f" from {node['foreignCollection'].split('.')[-1]}"
        if node["stage"] == "COLLSCAN":
            scans.append(collection)
        lines.append("  " * depth + label)
        depth += 1
    for key in _CHILDREN:
        child = node.get(key)
        if isinstance(child, list):
            for item in child:
                _plan_tree(item, depth, lines, indexes, scans, collection)
        elif isinstance(child, dict):
            _plan_tree(child, depth, lines, indexes, scans, collection)


def summarize_mongo_explain(report, collection, pipeline):
    """Reduce an aggregate explain (classic or slot-based engine) to readable text."""
    lines, indexes, scans = [], [], []
    totals = {"keys": 0, "docs": 0}

    def visit(node):
        if isinstance(node, dict):
            if "queryPlanner" in node:
                winning = node["queryPlanner"].get("winningPlan", {})
                _plan_tree(winning, 1, lines, indexes, scans, collection)
            stats = node.get("executionStats")
            if isinstance(stats, dict):
                totals["keys"] += stats.get("totalKeysExamined", 0)
                totals["docs"] += stats.get("totalDocsExamined", 0)
            for key, value in node.items():
                if key not in _SKIP and key not in ("queryPlanner", "executionStats"):
                    visit(value)
        elif isinstance(node, list):
            for item in node:
                visit(item)

    visit(report)
    # Stages MongoDB ran outside the query layer ($lookup, $setWindowFields...).
    for stage in report.get("stages", []):
        name = next(iter(stage))
        if name == "$cursor":
            continue
        detail = name
        if "indexesUsed" in stage:
            detail += f" (indexes used: {', '.join(stage['indexesUsed']) or 'none'}" \
                      f", collection scans: {stage.get('collectionScans', 0)})"
            indexes.extend(stage["indexesUsed"])
            if stage.get("collectionScans"):
                scans.append(stage[name].get("from", "?"))
        totals["docs"] += stage.get("totalDocsExamined", 0)
        totals["keys"] += stage.get("totalKeysExamined", 0)
        lines.append("  " + detail)
    head = [f"pipeline on {collection}: " + " -> ".join(next(iter(s)) for s in pipeline),
            "plan:"]
    tail = [f"keys examined: {totals['keys']:,}  documents examined: {totals['docs']:,}"]
    return Plan("\n".join(head + lines + tail), indexes, scans, report)


# ==================================================================== factory

def open_engine(name):
    if name == "sqlite":
        return SQLiteEngine()
    if name == "postgres":
        return PostgresEngine()
    if name.startswith("mongo_"):
        return MongoEngine(name.removeprefix("mongo_"))
    raise ValueError(f"unknown engine {name!r}")


def supports(engine, query):
    return getattr(engine, "supports", lambda q: True)(query)
