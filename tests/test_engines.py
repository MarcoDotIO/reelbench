"""Every engine must return exactly the oracle's rows, with and without indexes."""
import sqlite3

import pytest

from reelbench import compare, oracle, queries
from reelbench.engines import supports

# Extra parameter sets that exercise collation, rare genres and empty results.
CASES = [(q, {}) for q in queries.QUERIES] + [
    (queries.Q2, {"prefix": "Amé"}),      # accented
    (queries.Q2, {"prefix": "Café"}),
    (queries.Q2, {"prefix": "eX"}),       # lower-case first letter sorts after Z
    (queries.Q2, {"prefix": "'2"}),       # punctuation
    (queries.Q2, {"prefix": "Zzz"}),      # no matches
    (queries.Q3, {"genre": "Film-Noir", "min_votes": 0}),
    (queries.Q3, {"genre": "Sci-Fi", "min_votes": 50, "limit": 5}),
    (queries.Q4, {"min_votes": 0}),
    (queries.Q5, {"first_year": 1930, "last_year": 2026, "min_votes": 20, "top": 1}),
    (queries.Q6, {"min_votes": 5000}),
    (queries.Q7, {"min_votes": 0, "limit": 50}),
    (queries.Q8, {"min_votes": 0}),
]
IDS = [f"{q.key}-{i}" for i, (q, _) in enumerate(CASES)]


def _check(engine, dataset, query, overrides):
    params = query.params(overrides)
    if "title_id" in params and params["title_id"] is None:
        params["title_id"] = engine.most_voted_title()
    expected = oracle.answer(query, dataset, params)
    result = compare.compare(expected, engine.run(query, params), query.columns)
    assert result.equal, f"{engine.name} {query.key} {overrides}: {result.detail}"


@pytest.mark.parametrize("indexed", [False, True], ids=["baseline", "indexed"])
@pytest.mark.parametrize("query,overrides", CASES, ids=IDS)
def test_sqlite_matches_oracle(sqlite_engine, dataset, query, overrides, indexed):
    sqlite_engine.set_indexes(indexed)
    _check(sqlite_engine, dataset, query, overrides)


@pytest.mark.parametrize("indexed", [False, True], ids=["baseline", "indexed"])
@pytest.mark.parametrize("query,overrides", CASES, ids=IDS)
def test_postgres_matches_oracle(postgres_engine, dataset, query, overrides, indexed):
    postgres_engine.set_indexes(indexed)
    _check(postgres_engine, dataset, query, overrides)


@pytest.mark.parametrize("indexed", [False, True], ids=["baseline", "indexed"])
@pytest.mark.parametrize("model", ["ref", "embed", "ref_alt"])
@pytest.mark.parametrize("query,overrides", CASES, ids=IDS)
def test_mongo_matches_oracle(mongo_engines, dataset, query, overrides, model, indexed):
    engine = mongo_engines[model]
    if not supports(engine, query):
        pytest.skip("no ratings-first pipeline for this query")
    engine.set_indexes(indexed)
    _check(engine, dataset, query, overrides)


def test_indexes_change_the_plan(sqlite_engine):
    params = queries.Q2.params()
    sqlite_engine.set_indexes(False)
    assert not sqlite_engine.explain(queries.Q2, params).uses_secondary_index
    sqlite_engine.set_indexes(True)
    assert "titles_primary_title" in sqlite_engine.explain(queries.Q2, params).indexes


def test_sqlite_constraints_reject_bad_rows(sqlite_engine):
    connection = sqlite_engine.connection
    connection.execute("PRAGMA foreign_keys = ON")
    with pytest.raises(sqlite3.IntegrityError):  # rating out of range
        connection.execute("INSERT INTO ratings VALUES ('tt0000001', 11.0, 5)")
    with pytest.raises(sqlite3.IntegrityError):  # unknown title
        connection.execute("INSERT INTO title_genres VALUES ('tt9999999x', 'Drama')")
    with pytest.raises(sqlite3.IntegrityError):  # STRICT table refuses text in an INTEGER column
        connection.execute("INSERT INTO titles VALUES ('tt9999999y', 'movie', 'X', 'soon', 90)")
    connection.rollback()
