"""Deterministic generator for IMDb-shaped test data.

IMDb's non-commercial datasets may not be republished, so a public repository
cannot ship them. This module writes files with the same names, columns and
encoding conventions (tab separated, ``\\N`` for missing values, genres as an
alphabetical comma list) as ``title.basics.tsv.gz`` and ``title.ratings.tsv.gz``,
so the loader treats synthetic and real data identically.

The distributions are rough imitations of the real ones:

* title types, genres and release years are drawn from weighted tables;
* vote counts follow a Pareto (heavy-tailed) law: most titles have a few
  dozen votes and a handful have millions;
* ratings centre near 6 and drift slightly upward with popularity.

Titles include accented, CJK and lower-case words on purpose, because those
are where engines disagree about sorting and case rules.
"""
import gzip
import hashlib
import math
import random
from pathlib import Path

BASICS_HEADER = [
    "tconst", "titleType", "primaryTitle", "originalTitle", "isAdult",
    "startYear", "endYear", "runtimeMinutes", "genres",
]
RATINGS_HEADER = ["tconst", "averageRating", "numVotes"]

TITLE_TYPES = {
    "movie": 42, "tvEpisode": 22, "short": 14, "tvSeries": 7,
    "tvMovie": 7, "video": 5, "videoGame": 3,
}
RATED_SHARE = {
    "movie": 0.62, "tvEpisode": 0.35, "short": 0.30, "tvSeries": 0.60,
    "tvMovie": 0.45, "video": 0.40, "videoGame": 0.45,
}
GENRES = {
    "Drama": 30, "Comedy": 18, "Documentary": 14, "Action": 7, "Romance": 6,
    "Thriller": 6, "Crime": 6, "Horror": 5, "Adventure": 4, "Animation": 3,
    "Family": 3, "Mystery": 3, "Biography": 3, "Fantasy": 2.5, "Music": 2.5,
    "Sci-Fi": 2, "History": 2, "Sport": 1.2, "War": 1.2, "Musical": 1,
    "Talk-Show": 1, "Reality-TV": 1, "News": 1, "Western": 0.8,
    "Game-Show": 0.5, "Film-Noir": 0.2,
}
ADJECTIVES = [
    "Last", "Lost", "Dark", "Silent", "Final", "Secret", "Broken", "Golden",
    "Little", "Wild", "Hidden", "Long", "Red", "Blue", "Black", "White",
    "Cold", "Burning", "Forgotten", "Electric", "Crimson", "Quiet", "Iron",
    "Midnight", "Endless", "Savage", "Gentle", "Fallen", "Distant", "Perfect",
    "Bitter", "Strange", "Hollow", "Sweet", "Eternal", "Restless", "Velvet",
    "Frozen", "Sacred", "Wicked",
]
NOUNS = [
    "Night", "Road", "House", "River", "City", "Dream", "Heart", "Game",
    "Storm", "Summer", "Winter", "Shadow", "King", "Queen", "Ghost", "Garden",
    "Island", "Mountain", "Train", "Letter", "Promise", "Machine", "Kingdom",
    "Stranger", "Family", "Mirror", "Voyage", "Empire", "Song", "Detective",
    "Witness", "Frontier", "Harbor", "Circus", "Orchard", "Lighthouse",
    "Café", "Señorita", "Noël", "Fjord", "Diva", "Matador", "Bazaar",
    "Samurai", "Odyssey", "Paradox", "Horizon", "Echo", "Labyrinth", "Comet",
    "Signal", "Archive", "Carnival", "Monsoon", "Avalanche", "Requiem",
]
PLACES = [
    "Paris", "Tokyo", "Chicago", "Akron", "Kent", "Cairo", "Berlin", "Lagos",
    "Mumbai", "Lima", "Oslo", "Kraków", "São Paulo", "Zürich", "Málaga",
    "Reykjavík", "Montréal", "東京", "Ohio", "Texas", "the Valley", "the North",
]
NAMES = [
    "Amélie", "Zoë", "Juan", "Mei", "Olga", "Kwame", "Ingrid", "Ravi",
    "Lucía", "Hiro", "Fatima", "Sven", "Chloé", "Björn", "Aiko", "Mateo",
]
LOWER_STARTS = ["eXistence", "iDentity", "a bout de souffle", "mother!", "dune", "vertigo"]


def _zipf_weights(n, exponent=0.8):
    return [1 / (rank ** exponent) for rank in range(1, n + 1)]


class _Picker:
    """Weighted choice with precomputed cumulative weights (fast in a loop)."""

    def __init__(self, items, weights):
        self.items = list(items)
        self.cumulative = []
        total = 0.0
        for weight in weights:
            total += weight
            self.cumulative.append(total)

    def __call__(self, rng):
        return rng.choices(self.items, cum_weights=self.cumulative, k=1)[0]


def _year_picker():
    years = list(range(1894, 2027))
    # Production grows roughly exponentially, with a wartime dip.
    weights = []
    for year in years:
        weight = math.exp(0.04 * (year - 1894))
        if 1940 <= year <= 1945:
            weight *= 0.6
        if year == 2026:
            weight *= 0.5  # the current year is incomplete
        weights.append(weight)
    return _Picker(years, weights)


class TitleFactory:
    def __init__(self, rng):
        self.rng = rng
        self.adjective = _Picker(ADJECTIVES, _zipf_weights(len(ADJECTIVES)))
        self.noun = _Picker(NOUNS, _zipf_weights(len(NOUNS)))
        self.place = _Picker(PLACES, _zipf_weights(len(PLACES), 0.5))
        self.name = _Picker(NAMES, _zipf_weights(len(NAMES), 0.5))
        self.patterns = _Picker(range(9), [14, 16, 12, 10, 8, 8, 6, 4, 2])

    def __call__(self):
        rng = self.rng
        pattern = self.patterns(rng)
        adjective, noun = self.adjective(rng), self.noun(rng)
        if pattern == 0:
            title = f"The {adjective} {noun}"
        elif pattern == 1:
            title = f"{adjective} {noun}"
        elif pattern == 2:
            title = f"The {noun}"
        elif pattern == 3:
            title = f"{noun} of {self.noun(rng)}"
        elif pattern == 4:
            title = f"{self.name(rng)}'s {noun}"
        elif pattern == 5:
            title = f"A {noun} in {self.place(rng)}"
        elif pattern == 6:
            title = f"{noun} {rng.randint(2, 6)}"
        elif pattern == 7:
            title = f"'{rng.randint(20, 99)}: {adjective} {noun}"
        else:
            title = f"{rng.choice(LOWER_STARTS)} {noun.lower()}"
        return title


def generate(out_dir, titles=100_000, seed=2026):
    """Write title.basics.tsv.gz and title.ratings.tsv.gz into ``out_dir``.

    Returns a dict with row counts and a SHA-256 over both files' contents so
    tests (and readers of the paper) can confirm they built the same data.
    """
    if titles <= 0:
        raise ValueError("titles must be positive")
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    rng = random.Random(seed)
    make_title = TitleFactory(rng)
    title_type = _Picker(TITLE_TYPES, TITLE_TYPES.values())
    genre = _Picker(GENRES, GENRES.values())
    year = _year_picker()

    digest = hashlib.sha256()
    basics_path = out_dir / "title.basics.tsv.gz"
    ratings_path = out_dir / "title.ratings.tsv.gz"
    number = 0
    rated = 0
    # mtime=0 keeps the gzip bytes identical between runs.
    with gzip.GzipFile(basics_path, "wb", mtime=0) as basics_raw, \
            gzip.GzipFile(ratings_path, "wb", mtime=0) as ratings_raw:
        def write(handle, fields):
            line = ("\t".join(fields) + "\n").encode("utf-8")
            digest.update(line)
            handle.write(line)

        write(basics_raw, BASICS_HEADER)
        write(ratings_raw, RATINGS_HEADER)
        for _ in range(titles):
            number += rng.randint(1, 12)
            tconst = f"tt{number:07d}"
            kind = title_type(rng)
            primary = make_title()
            original = primary if rng.random() > 0.08 else primary.upper()
            adult = "1" if rng.random() < 0.01 else "0"
            start = None if rng.random() < 0.03 else year(rng)
            end = None
            if kind == "tvSeries" and start is not None and rng.random() < 0.6:
                end = min(2026, start + rng.randint(0, 12))
            runtime = _runtime(rng, kind)
            if rng.random() < 0.05:
                genres = None
            else:
                count = rng.choices((1, 2, 3), weights=(45, 30, 25))[0]
                picked = set()
                while len(picked) < count:
                    picked.add(genre(rng))
                genres = ",".join(sorted(picked))
            write(basics_raw, [
                tconst, kind, primary, original, adult,
                _n(start), _n(end), _n(runtime), genres or r"\N",
            ])
            if rng.random() < RATED_SHARE[kind]:
                votes = min(3_000_000, int(5 * rng.paretovariate(0.45)))
                spread = 0.9 + 1.4 / math.log10(votes + 10)
                lift = 0.18 * math.log10(votes / 100)
                rating = rng.gauss(6.1 + lift, spread)
                rating = min(10.0, max(1.0, round(rating, 1)))
                write(ratings_raw, [tconst, f"{rating:.1f}", str(votes)])
                rated += 1
    return {
        "titles": titles,
        "ratings": rated,
        "seed": seed,
        "sha256": digest.hexdigest(),
        "files": [str(basics_path), str(ratings_path)],
    }


def _runtime(rng, kind):
    if rng.random() < 0.12:
        return None
    if kind in ("movie", "tvMovie"):
        return max(40, min(300, int(rng.gauss(98, 22))))
    if kind == "short":
        return rng.randint(1, 39)
    if kind in ("tvEpisode", "tvSeries"):
        return rng.choice((22, 25, 30, 42, 45, 50, 60))
    return max(1, int(rng.gauss(70, 30)))


def _n(value):
    return r"\N" if value is None else str(value)
