"""Read IMDb-format TSV archives (real or synthetic) into plain Python records.

The same records feed every loader, so all three engines start from exactly
the same rows. Missing values (``\\N``) become ``None``.
"""
import csv
import gzip
import sys
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

IMDB_BASE_URL = "https://datasets.imdbws.com/"
IMDB_FILES = ("title.basics.tsv.gz", "title.ratings.tsv.gz")

# IMDb rows can be long; the csv module's default field limit is 128 KiB.
csv.field_size_limit(sys.maxsize)


@dataclass
class Title:
    title_id: str
    title_type: str
    primary_title: str
    start_year: int | None
    runtime_minutes: int | None
    genres: list[str] = field(default_factory=list)


@dataclass
class Rating:
    title_id: str
    average_rating: float
    num_votes: int


@dataclass
class Dataset:
    titles: list[Title]
    ratings: list[Rating]

    @property
    def genre_rows(self):
        return [(t.title_id, g) for t in self.titles for g in t.genres]

    def summary(self):
        return {
            "titles": len(self.titles),
            "ratings": len(self.ratings),
            "title_genres": sum(len(t.genres) for t in self.titles),
        }


def _int(value):
    return None if value == r"\N" or value == "" else int(value)


def _rows(path):
    with gzip.open(path, "rt", encoding="utf-8", newline="") as source:
        yield from csv.DictReader(source, delimiter="\t", quoting=csv.QUOTE_NONE)


def read_dataset(source_dir, types=None, limit=0, include_adult=False):
    """Read titles (optionally filtered by type) and the ratings that match them.

    ``types`` is an iterable of IMDb ``titleType`` values, or None for all.
    ``limit`` caps the number of titles (0 means no cap).
    """
    source_dir = Path(source_dir)
    for name in IMDB_FILES:
        if not (source_dir / name).is_file():
            raise FileNotFoundError(source_dir / name)
    wanted = set(types) if types else None
    titles = []
    for row in _rows(source_dir / "title.basics.tsv.gz"):
        if wanted and row["titleType"] not in wanted:
            continue
        if row["isAdult"] != "0" and not include_adult:
            continue
        runtime = _int(row["runtimeMinutes"])
        if runtime is not None and runtime <= 0:
            runtime = None  # real IMDb has a few zero runtimes; the schema forbids them
        genres = [] if row["genres"] == r"\N" else row["genres"].split(",")
        titles.append(Title(
            title_id=row["tconst"],
            title_type=row["titleType"],
            primary_title=row["primaryTitle"],
            start_year=_int(row["startYear"]),
            runtime_minutes=runtime,
            genres=sorted(set(genres)),
        ))
        if limit and len(titles) >= limit:
            break
    ids = {t.title_id for t in titles}
    ratings = [
        Rating(row["tconst"], float(row["averageRating"]), int(row["numVotes"]))
        for row in _rows(source_dir / "title.ratings.tsv.gz")
        if row["tconst"] in ids
    ]
    return Dataset(titles, ratings)


def download_imdb(target_dir):
    """Fetch the two IMDb archives used here (about 200 MB together).

    IMDb's datasets are licensed for personal and non-commercial use only;
    keep the downloaded files out of any public repository.
    """
    target_dir = Path(target_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    for name in IMDB_FILES:
        destination = target_dir / name
        if destination.is_file() and destination.stat().st_size > 0:
            print(f"{destination} already present; keeping it.")
            continue
        partial = destination.with_suffix(destination.suffix + ".partial")
        print(f"Downloading {IMDB_BASE_URL + name} ...")
        with urllib.request.urlopen(IMDB_BASE_URL + name, timeout=60) as response, \
                partial.open("wb") as out:
            while block := response.read(1 << 20):
                out.write(block)
        partial.rename(destination)
    return [target_dir / name for name in IMDB_FILES]
