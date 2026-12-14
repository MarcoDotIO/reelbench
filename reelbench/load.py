"""Load one Dataset into SQLite, PostgreSQL and MongoDB.

Each loader replaces only the objects this project owns: the SQLite file at
the configured path, one PostgreSQL schema, and three MongoDB collections.
Relational loads run inside a single transaction, so a failed load leaves
the previous data untouched.
"""
import sqlite3
import time
from pathlib import Path

import psycopg
from psycopg import sql
from pymongo import MongoClient

from . import config
from .schema import POSTGRES_SCHEMA, SQLITE_SCHEMA


def _rows(dataset):
    titles = [
        (t.title_id, t.title_type, t.primary_title, t.start_year, t.runtime_minutes)
        for t in dataset.titles
    ]
    ratings = [(r.title_id, r.average_rating, r.num_votes) for r in dataset.ratings]
    return titles, ratings, dataset.genre_rows


def load_sqlite(dataset, path=None):
    path = Path(path or config.SQLITE_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".loading")
    temporary.unlink(missing_ok=True)
    started = time.perf_counter()
    titles, ratings, genres = _rows(dataset)
    connection = sqlite3.connect(temporary)
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA journal_mode = OFF")  # bulk load into a fresh file
        with connection:
            connection.executescript(SQLITE_SCHEMA)
            connection.executemany("INSERT INTO titles VALUES (?, ?, ?, ?, ?)", titles)
            connection.executemany("INSERT INTO ratings VALUES (?, ?, ?)", ratings)
            connection.executemany("INSERT INTO title_genres VALUES (?, ?)", genres)
        connection.execute("ANALYZE")
        connection.execute("PRAGMA journal_mode = WAL")
    finally:
        connection.close()
    temporary.replace(path)  # swap in only after a complete load
    return time.perf_counter() - started


def load_postgres(dataset, url=None, schema=None):
    url = url or config.DATABASE_URL
    schema = schema or config.PG_SCHEMA
    started = time.perf_counter()
    titles, ratings, genres = _rows(dataset)
    with psycopg.connect(url) as connection:  # commits on success, rolls back on error
        connection.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema)))
        connection.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        connection.execute(sql.SQL("SET LOCAL search_path TO {}").format(sql.Identifier(schema)))
        connection.execute(POSTGRES_SCHEMA)
        with connection.cursor() as cursor:
            for table, rows in (("titles", titles), ("ratings", ratings), ("title_genres", genres)):
                statement = sql.SQL("COPY {} FROM STDIN").format(sql.Identifier(table))
                with cursor.copy(statement) as copy:
                    for row in rows:
                        copy.write_row(row)
    with psycopg.connect(url, autocommit=True) as connection:
        connection.execute(sql.SQL("ANALYZE {}.titles, {}.ratings, {}.title_genres").format(
            *[sql.Identifier(schema)] * 3))
    return time.perf_counter() - started


def mongo_documents(dataset):
    """Build documents for both MongoDB models. Absent values are omitted, not null."""
    ratings = {r.title_id: r for r in dataset.ratings}
    referenced, embedded = [], []
    for t in dataset.titles:
        doc = {"_id": t.title_id, "title_type": t.title_type, "primary_title": t.primary_title}
        if t.start_year is not None:
            doc["start_year"] = t.start_year
        if t.runtime_minutes is not None:
            doc["runtime_minutes"] = t.runtime_minutes
        if t.genres:
            doc["genres"] = t.genres
        referenced.append(doc)
        rating = ratings.get(t.title_id)
        if rating is None:
            embedded.append(dict(doc))
        else:
            embedded.append({**doc, "rating": {
                "average_rating": rating.average_rating, "num_votes": rating.num_votes}})
    rating_docs = [
        {"_id": r.title_id, "average_rating": r.average_rating, "num_votes": r.num_votes}
        for r in dataset.ratings
    ]
    return referenced, rating_docs, embedded


def load_mongo(dataset, uri=None, database=None, batch=10_000):
    started = time.perf_counter()
    referenced, rating_docs, embedded = mongo_documents(dataset)
    with MongoClient(uri or config.MONGODB_URI, serverSelectionTimeoutMS=5000) as client:
        db = client[database or config.MONGODB_DATABASE]
        for name, docs in (("titles", referenced), ("ratings", rating_docs),
                           ("titles_embedded", embedded)):
            db.drop_collection(name)
            collection = db[name]
            for start in range(0, len(docs), batch):
                collection.insert_many(docs[start:start + batch], ordered=False)
    return time.perf_counter() - started
