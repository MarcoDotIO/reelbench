import re
from decimal import Decimal

import pytest

from reelbench import compare, oracle, queries
from reelbench.engines import to_psycopg


def test_prefix_bounds():
    assert queries.prefix_bounds("The Last") == ("The Last", "The Lasu")
    assert queries.prefix_bounds("Café") == ("Café", "Cafê")
    with pytest.raises(ValueError):
        queries.prefix_bounds("")


def test_to_psycopg_rewrites_only_placeholders():
    assert to_psycopg("WHERE a = :x AND b >= :min_votes") == \
        "WHERE a = %(x)s AND b >= %(min_votes)s"
    assert to_psycopg("SELECT a::text") == "SELECT a::text"


@pytest.mark.parametrize("query", queries.QUERIES, ids=lambda q: q.key)
def test_every_placeholder_has_a_parameter(query):
    names = set(re.findall(r"(?<![:\w]):([A-Za-z_]\w*)", query.sql))
    assert names <= set(query.params())


@pytest.mark.parametrize("query", queries.QUERIES, ids=lambda q: q.key)
def test_every_query_has_an_oracle_and_pipelines(query):
    assert query.key in oracle.ORACLES
    params = query.params({"title_id": "tt0000001"})
    for model in ["ref", "embed"] + (["ref_alt"] if query.has_alt else []):
        collection, pipeline = query.pipeline(params, model)
        assert collection in {"titles", "ratings", "titles_embedded"}
        assert pipeline and all(len(stage) == 1 for stage in pipeline)


def test_compare_normalizes_driver_types():
    columns = ["a", "b", "c"]
    assert compare.compare([{"a": 1, "b": 6.1, "c": None}],
                           [{"a": Decimal("1"), "b": Decimal("6.1"), "c": None}], columns).equal
    assert compare.compare([{"a": 1.0, "b": "x", "c": None}],
                           [{"a": 1.0 + 1e-12, "b": "x"}], columns).equal  # missing == NULL
    assert not compare.compare([{"a": 1, "b": "x", "c": None}],
                               [{"a": 1, "b": "y", "c": None}], columns).equal
    assert not compare.compare([{"a": 1}], [], columns).equal
    assert not compare.compare([{"a": None}], [{"a": 0}], ["a"]).equal
