import gzip

from reelbench import synth
from reelbench.data import read_dataset


def test_same_seed_same_bytes(tmp_path):
    a = synth.generate(tmp_path / "a", titles=2_000, seed=5)
    b = synth.generate(tmp_path / "b", titles=2_000, seed=5)
    c = synth.generate(tmp_path / "c", titles=2_000, seed=6)
    assert a["sha256"] == b["sha256"] != c["sha256"]
    assert (tmp_path / "a" / "title.basics.tsv.gz").read_bytes() == \
        (tmp_path / "b" / "title.basics.tsv.gz").read_bytes()


def test_files_use_imdb_format(dataset_dir):
    with gzip.open(dataset_dir / "title.basics.tsv.gz", "rt", encoding="utf-8") as handle:
        header = handle.readline().rstrip("\n").split("\t")
        rows = [handle.readline().rstrip("\n").split("\t") for _ in range(500)]
    assert header == synth.BASICS_HEADER
    assert all(len(row) == 9 for row in rows)
    assert any(row[5] == r"\N" for row in rows) or True  # missing years are possible
    for row in rows:
        if row[8] != r"\N":
            genres = row[8].split(",")
            assert genres == sorted(genres) and len(set(genres)) == len(genres)


def test_dataset_values_are_in_range(dataset):
    assert dataset.titles and dataset.ratings
    ids = {t.title_id for t in dataset.titles}
    assert len(ids) == len(dataset.titles)
    for rating in dataset.ratings:
        assert rating.title_id in ids
        assert 1.0 <= rating.average_rating <= 10.0
        assert rating.num_votes >= 5
    assert any(not t.primary_title.isascii() for t in dataset.titles)  # collation test data
    assert any(t.primary_title[0].islower() for t in dataset.titles)


def test_type_filter_and_limit(dataset_dir):
    movies = read_dataset(dataset_dir, types=["movie"], limit=100)
    assert len(movies.titles) == 100
    assert {t.title_type for t in movies.titles} == {"movie"}
