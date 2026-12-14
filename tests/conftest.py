"""Shared fixtures: a small synthetic dataset and one connection per engine.

SQLite tests always run. PostgreSQL and MongoDB tests use their own schema
(``reelbench_test``) and database (``reelbench_test``) and are skipped when
the servers are not reachable (start them with ``docker compose up -d``).
"""
import os

import pytest

from reelbench import config, data, engines, load, synth

TEST_SCHEMA = "reelbench_test"
TEST_DB = "reelbench_test"
# CI sets this so a missing server fails the build instead of skipping tests.
REQUIRE_SERVERS = os.environ.get("REELBENCH_REQUIRE_SERVERS") == "1"


def _unavailable(engine, error):
    if REQUIRE_SERVERS:
        raise error
    pytest.skip(f"{engine} unavailable: {type(error).__name__}")


@pytest.fixture(scope="session")
def dataset_dir(tmp_path_factory):
    directory = tmp_path_factory.mktemp("synthetic")
    synth.generate(directory, titles=8_000, seed=11)
    return directory


@pytest.fixture(scope="session")
def dataset(dataset_dir):
    return data.read_dataset(dataset_dir)


@pytest.fixture(scope="session")
def sqlite_engine(dataset, tmp_path_factory):
    path = tmp_path_factory.mktemp("sqlite") / "test.sqlite"
    load.load_sqlite(dataset, path)
    engine = engines.SQLiteEngine(path)
    yield engine
    engine.close()


@pytest.fixture(scope="session")
def postgres_engine(dataset):
    try:
        load.load_postgres(dataset, schema=TEST_SCHEMA)
    except Exception as error:  # server not running
        _unavailable("PostgreSQL", error)
    engine = engines.PostgresEngine(schema=TEST_SCHEMA)
    yield engine
    engine.connection.execute(f"DROP SCHEMA IF EXISTS {TEST_SCHEMA} CASCADE")
    engine.close()


@pytest.fixture(scope="session")
def mongo_engines(dataset):
    try:
        load.load_mongo(dataset, database=TEST_DB)
    except Exception as error:
        _unavailable("MongoDB", error)
    opened = {model: engines.MongoEngine(model, database=TEST_DB)
              for model in ("ref", "embed", "ref_alt")}
    yield opened
    opened["ref"].client.drop_database(TEST_DB)
    for engine in opened.values():
        engine.close()
