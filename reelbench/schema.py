"""Schemas and secondary indexes, kept side by side so the designs are easy to compare.

Relational side (SQLite and PostgreSQL)
    Three normalized tables. Genres move out of IMDb's comma-separated
    column into ``title_genres`` so that "movies in genre X" is an indexed
    equality lookup rather than a substring search (first normal form).

Document side (MongoDB), two models of the same data
    *referenced*: ``titles`` and ``ratings`` share ``_id`` and are joined with
    ``$lookup``, the shape used in the course's MongoDB chapters.
    *embedded*: ``titles_embedded`` stores each rating inside its title
    document, so most questions need no join at all.

The secondary indexes are the same logical set on every engine so the
"indexed" benchmark compares like with like.
"""

SQLITE_SCHEMA = """
CREATE TABLE titles (
    title_id        TEXT PRIMARY KEY,
    title_type      TEXT NOT NULL,
    primary_title   TEXT NOT NULL,
    start_year      INTEGER CHECK (start_year BETWEEN 1870 AND 2100),
    runtime_minutes INTEGER CHECK (runtime_minutes > 0)
) STRICT;

CREATE TABLE ratings (
    title_id       TEXT PRIMARY KEY REFERENCES titles (title_id),
    average_rating REAL NOT NULL CHECK (average_rating BETWEEN 1 AND 10),
    num_votes      INTEGER NOT NULL CHECK (num_votes >= 0)
) STRICT;

CREATE TABLE title_genres (
    title_id TEXT NOT NULL REFERENCES titles (title_id),
    genre    TEXT NOT NULL,
    PRIMARY KEY (title_id, genre)
) STRICT;
"""

# COLLATE "C" makes PostgreSQL compare text by code point, as SQLite (BINARY)
# and MongoDB (simple collation) do. Without it, a server created with a
# locale such as en_US.UTF-8 sorts and range-filters titles differently, and
# its plain b-tree indexes cannot serve prefix searches.
POSTGRES_SCHEMA = """
CREATE TABLE titles (
    title_id        text COLLATE "C" PRIMARY KEY,
    title_type      text COLLATE "C" NOT NULL,
    primary_title   text COLLATE "C" NOT NULL,
    start_year      integer CHECK (start_year BETWEEN 1870 AND 2100),
    runtime_minutes integer CHECK (runtime_minutes > 0)
);

CREATE TABLE ratings (
    title_id       text COLLATE "C" PRIMARY KEY REFERENCES titles (title_id),
    average_rating numeric(3, 1) NOT NULL CHECK (average_rating BETWEEN 1 AND 10),
    num_votes      integer NOT NULL CHECK (num_votes >= 0)
);

CREATE TABLE title_genres (
    title_id text COLLATE "C" NOT NULL REFERENCES titles (title_id),
    genre    text COLLATE "C" NOT NULL,
    PRIMARY KEY (title_id, genre)
);
"""

# name -> CREATE statement; identical text works on SQLite and PostgreSQL.
SQL_INDEXES = {
    "titles_primary_title": "CREATE INDEX titles_primary_title ON titles (primary_title)",
    "titles_start_year": "CREATE INDEX titles_start_year ON titles (start_year)",
    "title_genres_genre": "CREATE INDEX title_genres_genre ON title_genres (genre, title_id)",
    "ratings_num_votes": "CREATE INDEX ratings_num_votes ON ratings (num_votes)",
}

# collection -> list of (index name, key specification)
MONGO_REF_INDEXES = {
    "titles": [
        ("primary_title_1", [("primary_title", 1)]),
        ("start_year_1", [("start_year", 1)]),
        ("genres_1", [("genres", 1)]),
    ],
    "ratings": [
        ("num_votes_1", [("num_votes", 1)]),
    ],
}
MONGO_EMBED_INDEXES = {
    "titles_embedded": [
        ("primary_title_1", [("primary_title", 1)]),
        ("start_year_1", [("start_year", 1)]),
        ("genres_1", [("genres", 1)]),
        ("rating.num_votes_1", [("rating.num_votes", 1)]),
    ],
}
