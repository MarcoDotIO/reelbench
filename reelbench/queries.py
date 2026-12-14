"""The query catalog: eight questions, each answered by every engine.

Every query has
* one SQL text shared by SQLite and PostgreSQL (``:name`` parameters),
* a MongoDB pipeline for the *referenced* model (titles + ratings, $lookup),
* a MongoDB pipeline for the *embedded* model (rating inside each title),
* a column list and a total ORDER BY, so results can be compared row by row.

Some queries also carry a second referenced pipeline (``mongo_ref_alt``) that
starts from ``ratings`` instead of ``titles``. SQL leaves join order to the
planner, but a pipeline runs its stages in the order written, so the two
versions show how much that choice costs.
"""
from dataclasses import dataclass, field
from typing import Callable

# ---------------------------------------------------------------- helpers

LOOKUP_RATING = [
    {"$lookup": {"from": "ratings", "localField": "_id", "foreignField": "_id", "as": "r"}},
    {"$unwind": "$r"},
]


def _rating(model):
    """Where the rating sub-document lives in each model."""
    return "r" if model == "ref" else "rating"


def _join_rating(model):
    return LOOKUP_RATING if model == "ref" else []


def prefix_bounds(prefix):
    """Turn a prefix into a half-open range [lo, hi) that any b-tree can use.

    'The Last' -> ('The Last', 'The Lasu'). This is exactly what a planner
    does internally for LIKE 'The Last%' when the collation allows it.
    """
    if not prefix:
        raise ValueError("prefix must not be empty")
    last = prefix[-1]
    if ord(last) >= 0x10FFFF:
        raise ValueError("prefix ends in the highest code point")
    return prefix, prefix[:-1] + chr(ord(last) + 1)


@dataclass(frozen=True)
class Query:
    key: str
    title: str
    question: str
    columns: list[str]
    defaults: dict
    sql: str
    mongo: Callable[[dict, str], tuple[str, list]]
    topics: list[str] = field(default_factory=list)
    prepare: Callable[[dict], dict] | None = None
    has_alt: bool = False

    def params(self, overrides=None):
        params = dict(self.defaults)
        params.update(overrides or {})
        if self.prepare:
            params.update(self.prepare(params))
        return params

    def pipeline(self, params, model):
        """model is 'ref', 'embed' or 'ref_alt'. Returns (collection, pipeline)."""
        return self.mongo(params, model)


# ---------------------------------------------------------------- Q1

def _q1(p, model):
    if model == "embed":
        return "titles_embedded", [
            {"$match": {"_id": p["title_id"]}},
            {"$project": {"_id": 0, "title_id": "$_id", "primary_title": 1, "title_type": 1,
                          "start_year": 1, "average_rating": "$rating.average_rating",
                          "num_votes": "$rating.num_votes"}},
        ]
    return "titles", [
        {"$match": {"_id": p["title_id"]}},
        {"$lookup": {"from": "ratings", "localField": "_id", "foreignField": "_id", "as": "r"}},
        {"$project": {"_id": 0, "title_id": "$_id", "primary_title": 1, "title_type": 1,
                      "start_year": 1, "average_rating": {"$first": "$r.average_rating"},
                      "num_votes": {"$first": "$r.num_votes"}}},
    ]


Q1 = Query(
    key="q1_lookup",
    title="Q1 Point lookup",
    question="Fetch one title and its rating by primary key.",
    columns=["title_id", "primary_title", "title_type", "start_year", "average_rating", "num_votes"],
    defaults={"title_id": None},  # None -> the most-voted title, resolved at run time
    sql="""
SELECT t.title_id, t.primary_title, t.title_type, t.start_year,
       r.average_rating, r.num_votes
FROM titles t
LEFT JOIN ratings r ON r.title_id = t.title_id
WHERE t.title_id = :title_id
""",
    mongo=_q1,
    topics=["primary keys", "joins vs. embedding", "client-server round trip"],
)


# ---------------------------------------------------------------- Q2

def _q2(p, model):
    match = {"primary_title": {"$gte": p["lo"], "$lt": p["hi"]}, "title_type": "movie"}
    if model == "embed":
        head = [{"$match": match},
                {"$addFields": {"num_votes": "$rating.num_votes"}}]
        coll = "titles_embedded"
    else:
        head = [{"$match": match},
                {"$lookup": {"from": "ratings", "localField": "_id", "foreignField": "_id",
                             "as": "r"}},
                {"$addFields": {"num_votes": {"$first": "$r.num_votes"}}}]
        coll = "titles"
    return coll, head + [
        {"$addFields": {"sort_votes": {"$ifNull": ["$num_votes", 0]}}},
        {"$sort": {"sort_votes": -1, "_id": 1}},
        {"$limit": p["limit"]},
        {"$project": {"_id": 0, "title_id": "$_id", "primary_title": 1, "start_year": 1,
                      "num_votes": 1}},
    ]


Q2 = Query(
    key="q2_prefix",
    title="Q2 Title prefix search",
    question="Most-voted movies whose title starts with a prefix (case-sensitive).",
    columns=["title_id", "primary_title", "start_year", "num_votes"],
    defaults={"prefix": "The Last Sam", "limit": 20},
    prepare=lambda p: dict(zip(("lo", "hi"), prefix_bounds(p["prefix"]))),
    sql="""
SELECT t.title_id, t.primary_title, t.start_year, r.num_votes
FROM titles t
LEFT JOIN ratings r ON r.title_id = t.title_id
WHERE t.primary_title >= :lo AND t.primary_title < :hi
  AND t.title_type = 'movie'
ORDER BY coalesce(r.num_votes, 0) DESC, t.title_id
LIMIT :limit
""",
    mongo=_q2,
    topics=["b-tree range scans", "collation", "outer joins"],
)


# ---------------------------------------------------------------- Q3

def _q3(p, model):
    project = {"$project": {"_id": 0, "title_id": "$_id", "primary_title": 1, "start_year": 1}}
    if model == "ref_alt":
        return "ratings", [
            {"$match": {"num_votes": {"$gte": p["min_votes"]}}},
            {"$lookup": {"from": "titles", "localField": "_id", "foreignField": "_id",
                         "as": "t"}},
            {"$unwind": "$t"},
            {"$match": {"t.genres": p["genre"], "t.title_type": "movie"}},
            {"$sort": {"average_rating": -1, "num_votes": -1, "_id": 1}},
            {"$limit": p["limit"]},
            {"$project": {"_id": 0, "title_id": "$_id", "primary_title": "$t.primary_title",
                          "start_year": "$t.start_year", "average_rating": 1, "num_votes": 1}},
        ]
    rating = _rating(model)
    project["$project"].update({"average_rating": f"${rating}.average_rating",
                                "num_votes": f"${rating}.num_votes"})
    match = {"genres": p["genre"], "title_type": "movie"}
    if model == "embed":
        match["rating.num_votes"] = {"$gte": p["min_votes"]}
        stages = [{"$match": match}]
    else:
        stages = [{"$match": match}, *LOOKUP_RATING,
                  {"$match": {"r.num_votes": {"$gte": p["min_votes"]}}}]
    return ("titles_embedded" if model == "embed" else "titles"), stages + [
        {"$sort": {f"{rating}.average_rating": -1, f"{rating}.num_votes": -1, "_id": 1}},
        {"$limit": p["limit"]},
        project,
    ]


Q3 = Query(
    key="q3_genre_top",
    title="Q3 Best movies in a genre",
    question="Top-rated movies in one genre among those with enough votes.",
    columns=["title_id", "primary_title", "start_year", "average_rating", "num_votes"],
    defaults={"genre": "Horror", "min_votes": 1000, "limit": 20},
    sql="""
SELECT t.title_id, t.primary_title, t.start_year, r.average_rating, r.num_votes
FROM title_genres g
JOIN titles t ON t.title_id = g.title_id
JOIN ratings r ON r.title_id = g.title_id
WHERE g.genre = :genre AND t.title_type = 'movie' AND r.num_votes >= :min_votes
ORDER BY r.average_rating DESC, r.num_votes DESC, t.title_id
LIMIT :limit
""",
    mongo=_q3,
    topics=["multikey indexes", "join order", "normalization"],
    has_alt=True,
)


# ---------------------------------------------------------------- Q4

def _q4(p, model):
    tail = [
        {"$sort": {"_id": 1}},
        {"$project": {"_id": 0, "decade": "$_id", "movies": 1, "mean_rating": 1,
                      "total_votes": 1}},
    ]
    if model == "ref_alt":
        return "ratings", [
            {"$match": {"num_votes": {"$gte": p["min_votes"]}}},
            {"$lookup": {"from": "titles", "localField": "_id", "foreignField": "_id",
                         "as": "t"}},
            {"$unwind": "$t"},
            {"$match": {"t.title_type": "movie", "t.start_year": {"$ne": None}}},
            {"$group": {
                "_id": {"$subtract": ["$t.start_year", {"$mod": ["$t.start_year", 10]}]},
                "movies": {"$sum": 1},
                "mean_rating": {"$avg": "$average_rating"},
                "total_votes": {"$sum": "$num_votes"},
            }},
        ] + tail
    rating = _rating(model)
    match = {"title_type": "movie", "start_year": {"$ne": None}}
    if model == "embed":
        match["rating.num_votes"] = {"$gte": p["min_votes"]}
        stages = [{"$match": match}]
    else:
        stages = [{"$match": match}, *LOOKUP_RATING,
                  {"$match": {"r.num_votes": {"$gte": p["min_votes"]}}}]
    group = {"$group": {
        "_id": {"$subtract": ["$start_year", {"$mod": ["$start_year", 10]}]},
        "movies": {"$sum": 1},
        "mean_rating": {"$avg": f"${rating}.average_rating"},
        "total_votes": {"$sum": f"${rating}.num_votes"},
    }}
    return ("titles_embedded" if model == "embed" else "titles"), stages + [group] + tail


Q4 = Query(
    key="q4_decades",
    title="Q4 Ratings by decade",
    question="Movie count, mean rating and total votes per decade (GROUP BY).",
    columns=["decade", "movies", "mean_rating", "total_votes"],
    defaults={"min_votes": 100},
    sql="""
SELECT (t.start_year / 10) * 10 AS decade,
       count(*) AS movies,
       avg(r.average_rating) AS mean_rating,
       sum(r.num_votes) AS total_votes
FROM titles t
JOIN ratings r ON r.title_id = t.title_id
WHERE t.title_type = 'movie' AND t.start_year IS NOT NULL
  AND r.num_votes >= :min_votes
GROUP BY decade
ORDER BY decade
""",
    mongo=_q4,
    topics=["aggregation", "$group", "join order"],
    has_alt=True,
)


# ---------------------------------------------------------------- Q5

def _q5(p, model):
    rating = _rating(model)
    match = {"title_type": "movie",
             "start_year": {"$gte": p["first_year"], "$lte": p["last_year"]}}
    if model == "embed":
        match["rating.num_votes"] = {"$gte": p["min_votes"]}
        stages = [{"$match": match}]
    else:
        stages = [{"$match": match}, *LOOKUP_RATING,
                  {"$match": {"r.num_votes": {"$gte": p["min_votes"]}}}]
    return ("titles_embedded" if model == "embed" else "titles"), stages + [
        {"$setWindowFields": {
            "partitionBy": "$start_year",
            "sortBy": {f"{rating}.average_rating": -1},
            "output": {"year_rank": {"$denseRank": {}}},
        }},
        {"$match": {"year_rank": {"$lte": p["top"]}}},
        {"$sort": {"start_year": 1, "year_rank": 1, f"{rating}.num_votes": -1, "_id": 1}},
        {"$project": {"_id": 0, "start_year": 1, "year_rank": 1, "title_id": "$_id",
                      "primary_title": 1, "average_rating": f"${rating}.average_rating",
                      "num_votes": f"${rating}.num_votes"}},
    ]


Q5 = Query(
    key="q5_rank_by_year",
    title="Q5 Best movies of each year",
    question="DENSE_RANK of movies by rating within each year of a range (window function).",
    columns=["start_year", "year_rank", "title_id", "primary_title", "average_rating",
             "num_votes"],
    defaults={"first_year": 1990, "last_year": 1999, "min_votes": 1000, "top": 3},
    sql="""
WITH ranked AS (
    SELECT t.title_id, t.primary_title, t.start_year, r.average_rating, r.num_votes,
           dense_rank() OVER (PARTITION BY t.start_year
                              ORDER BY r.average_rating DESC) AS year_rank
    FROM titles t
    JOIN ratings r ON r.title_id = t.title_id
    WHERE t.title_type = 'movie'
      AND t.start_year BETWEEN :first_year AND :last_year
      AND r.num_votes >= :min_votes
)
SELECT start_year, year_rank, title_id, primary_title, average_rating, num_votes
FROM ranked
WHERE year_rank <= :top
ORDER BY start_year, year_rank, num_votes DESC, title_id
""",
    mongo=_q5,
    topics=["window functions", "$setWindowFields", "range index"],
)


# ---------------------------------------------------------------- Q6

def _q6(p, model):
    match = {"title_type": "movie", "start_year": {"$ne": None}}
    if model == "embed":
        match["rating.num_votes"] = {"$gte": p["min_votes"]}
        stages = [{"$match": match}]
    else:
        stages = [{"$match": match}, *LOOKUP_RATING,
                  {"$match": {"r.num_votes": {"$gte": p["min_votes"]}}}]
    return ("titles_embedded" if model == "embed" else "titles"), stages + [
        {"$group": {"_id": "$start_year", "movies": {"$sum": 1}}},
        {"$setWindowFields": {
            "sortBy": {"_id": 1},
            "output": {
                "running_total": {"$sum": "$movies",
                                  "window": {"documents": ["unbounded", "current"]}},
                "previous": {"$shift": {"output": "$movies", "by": -1, "default": None}},
            },
        }},
        {"$sort": {"_id": 1}},
        {"$project": {"_id": 0, "start_year": "$_id", "movies": 1,
                      "change": {"$subtract": ["$movies", "$previous"]},
                      "running_total": 1}},
    ]


Q6 = Query(
    key="q6_running_total",
    title="Q6 Running total by year",
    question="Movies per year, change from the previous year (LAG) and running total.",
    columns=["start_year", "movies", "change", "running_total"],
    defaults={"min_votes": 100},
    sql="""
WITH yearly AS (
    SELECT t.start_year, count(*) AS movies
    FROM titles t
    JOIN ratings r ON r.title_id = t.title_id
    WHERE t.title_type = 'movie' AND t.start_year IS NOT NULL
      AND r.num_votes >= :min_votes
    GROUP BY t.start_year
)
SELECT start_year, movies,
       movies - lag(movies) OVER (ORDER BY start_year) AS change,
       sum(movies) OVER (ORDER BY start_year
                         ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS running_total
FROM yearly
ORDER BY start_year
""",
    mongo=_q6,
    topics=["window functions", "LAG / $shift", "running totals"],
)


# ---------------------------------------------------------------- Q7

def _q7(p, model):
    rating = _rating(model)
    match = {"title_type": "movie", "genres.1": {"$exists": True}}  # two or more genres
    if model == "embed":
        match["rating.num_votes"] = {"$gte": p["min_votes"]}
        stages = [{"$match": match}]
    else:
        stages = [{"$match": match}, *LOOKUP_RATING,
                  {"$match": {"r.num_votes": {"$gte": p["min_votes"]}}}]
    return ("titles_embedded" if model == "embed" else "titles"), stages + [
        {"$project": {"a": "$genres", "b": "$genres",
                      "rating": f"${rating}.average_rating"}},
        {"$unwind": "$a"},
        {"$unwind": "$b"},
        {"$match": {"$expr": {"$lt": ["$a", "$b"]}}},
        {"$group": {"_id": {"a": "$a", "b": "$b"}, "movies": {"$sum": 1},
                    "mean_rating": {"$avg": "$rating"}}},
        {"$sort": {"movies": -1, "_id.a": 1, "_id.b": 1}},
        {"$limit": p["limit"]},
        {"$project": {"_id": 0, "genre_a": "$_id.a", "genre_b": "$_id.b", "movies": 1,
                      "mean_rating": 1}},
    ]


Q7 = Query(
    key="q7_genre_pairs",
    title="Q7 Genre pairs",
    question="Which pairs of genres appear together most often (self-join vs. $unwind)?",
    columns=["genre_a", "genre_b", "movies", "mean_rating"],
    defaults={"min_votes": 100, "limit": 15},
    sql="""
SELECT g1.genre AS genre_a, g2.genre AS genre_b,
       count(*) AS movies, avg(r.average_rating) AS mean_rating
FROM title_genres g1
JOIN title_genres g2 ON g2.title_id = g1.title_id AND g1.genre < g2.genre
JOIN titles t ON t.title_id = g1.title_id
JOIN ratings r ON r.title_id = g1.title_id
WHERE t.title_type = 'movie' AND r.num_votes >= :min_votes
GROUP BY g1.genre, g2.genre
ORDER BY movies DESC, genre_a, genre_b
LIMIT :limit
""",
    mongo=_q7,
    topics=["self-joins", "$unwind", "arrays vs. junction tables"],
)


# ---------------------------------------------------------------- Q8

def _q8(p, model):
    rating = _rating(model)
    match = {"title_type": "movie", "runtime_minutes": {"$ne": None}}
    if model == "embed":
        match["rating.num_votes"] = {"$gte": p["min_votes"]}
        stages = [{"$match": match}]
    else:
        stages = [{"$match": match}, *LOOKUP_RATING,
                  {"$match": {"r.num_votes": {"$gte": p["min_votes"]}}}]
    return ("titles_embedded" if model == "embed" else "titles"), stages + [
        {"$bucket": {
            "groupBy": "$runtime_minutes",
            "boundaries": [0, 60, 90, 120, 150],
            "default": 150,  # everything 150 minutes and longer
            "output": {"movies": {"$sum": 1},
                       "mean_rating": {"$avg": f"${rating}.average_rating"}},
        }},
        {"$sort": {"_id": 1}},
        {"$project": {"_id": 0, "bucket": "$_id", "movies": 1, "mean_rating": 1}},
    ]


Q8 = Query(
    key="q8_runtime_buckets",
    title="Q8 Runtime histogram",
    question="Movies and mean rating per runtime bucket (CASE vs. $bucket).",
    columns=["bucket", "movies", "mean_rating"],
    defaults={"min_votes": 100},
    sql="""
SELECT CASE
         WHEN t.runtime_minutes < 60 THEN 0
         WHEN t.runtime_minutes < 90 THEN 60
         WHEN t.runtime_minutes < 120 THEN 90
         WHEN t.runtime_minutes < 150 THEN 120
         ELSE 150
       END AS bucket,
       count(*) AS movies,
       avg(r.average_rating) AS mean_rating
FROM titles t
JOIN ratings r ON r.title_id = t.title_id
WHERE t.title_type = 'movie' AND t.runtime_minutes IS NOT NULL
  AND r.num_votes >= :min_votes
GROUP BY bucket
ORDER BY bucket
""",
    mongo=_q8,
    topics=["CASE", "$bucket", "histograms"],
)


QUERIES = [Q1, Q2, Q3, Q4, Q5, Q6, Q7, Q8]
BY_KEY = {q.key: q for q in QUERIES}


def get(key):
    try:
        return BY_KEY[key]
    except KeyError:
        names = ", ".join(BY_KEY)
        raise KeyError(f"unknown query {key!r}; choose one of {names}") from None
