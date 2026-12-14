"""Plain-Python answers to every catalog query, computed straight from the records.

They are the test oracle: if SQLite, PostgreSQL and both MongoDB models all
agree with ten lines of obvious Python, the SQL and the pipelines are right.
(The course's optimization chapter compares Python loops with SQL the same way.)

Python compares strings by code point, the same order as SQLite's BINARY
collation, PostgreSQL's "C" collation and MongoDB's default simple collation.
"""
from collections import defaultdict


def _movies(dataset, min_votes):
    ratings = {r.title_id: r for r in dataset.ratings}
    for t in dataset.titles:
        r = ratings.get(t.title_id)
        if t.title_type == "movie" and r is not None and r.num_votes >= min_votes:
            yield t, r


def q1_lookup(dataset, p):
    ratings = {r.title_id: r for r in dataset.ratings}
    rows = []
    for t in dataset.titles:
        if t.title_id == p["title_id"]:
            r = ratings.get(t.title_id)
            rows.append({"title_id": t.title_id, "primary_title": t.primary_title,
                         "title_type": t.title_type, "start_year": t.start_year,
                         "average_rating": r.average_rating if r else None,
                         "num_votes": r.num_votes if r else None})
    return rows


def q2_prefix(dataset, p):
    ratings = {r.title_id: r for r in dataset.ratings}
    rows = []
    for t in dataset.titles:
        if t.title_type == "movie" and p["lo"] <= t.primary_title < p["hi"]:
            r = ratings.get(t.title_id)
            rows.append({"title_id": t.title_id, "primary_title": t.primary_title,
                         "start_year": t.start_year, "num_votes": r.num_votes if r else None})
    rows.sort(key=lambda row: (-(row["num_votes"] or 0), row["title_id"]))
    return rows[:p["limit"]]


def q3_genre_top(dataset, p):
    rows = [
        {"title_id": t.title_id, "primary_title": t.primary_title, "start_year": t.start_year,
         "average_rating": r.average_rating, "num_votes": r.num_votes}
        for t, r in _movies(dataset, p["min_votes"]) if p["genre"] in t.genres
    ]
    rows.sort(key=lambda row: (-row["average_rating"], -row["num_votes"], row["title_id"]))
    return rows[:p["limit"]]


def q4_decades(dataset, p):
    groups = defaultdict(list)
    for t, r in _movies(dataset, p["min_votes"]):
        if t.start_year is not None:
            groups[t.start_year // 10 * 10].append(r)
    return [
        {"decade": decade, "movies": len(rs),
         "mean_rating": sum(r.average_rating for r in rs) / len(rs),
         "total_votes": sum(r.num_votes for r in rs)}
        for decade, rs in sorted(groups.items())
    ]


def q5_rank_by_year(dataset, p):
    by_year = defaultdict(list)
    for t, r in _movies(dataset, p["min_votes"]):
        if t.start_year is not None and p["first_year"] <= t.start_year <= p["last_year"]:
            by_year[t.start_year].append((t, r))
    rows = []
    for year, members in by_year.items():
        distinct = sorted({r.average_rating for _, r in members}, reverse=True)
        rank_of = {rating: i + 1 for i, rating in enumerate(distinct)}  # dense rank
        for t, r in members:
            rank = rank_of[r.average_rating]
            if rank <= p["top"]:
                rows.append({"start_year": year, "year_rank": rank, "title_id": t.title_id,
                             "primary_title": t.primary_title,
                             "average_rating": r.average_rating, "num_votes": r.num_votes})
    rows.sort(key=lambda row: (row["start_year"], row["year_rank"], -row["num_votes"],
                               row["title_id"]))
    return rows


def q6_running_total(dataset, p):
    counts = defaultdict(int)
    for t, _ in _movies(dataset, p["min_votes"]):
        if t.start_year is not None:
            counts[t.start_year] += 1
    rows, running, previous = [], 0, None
    for year in sorted(counts):
        running += counts[year]
        rows.append({"start_year": year, "movies": counts[year],
                     "change": None if previous is None else counts[year] - previous,
                     "running_total": running})
        previous = counts[year]
    return rows


def q7_genre_pairs(dataset, p):
    groups = defaultdict(list)
    for t, r in _movies(dataset, p["min_votes"]):
        for a in t.genres:
            for b in t.genres:
                if a < b:
                    groups[(a, b)].append(r.average_rating)
    rows = [{"genre_a": a, "genre_b": b, "movies": len(v), "mean_rating": sum(v) / len(v)}
            for (a, b), v in groups.items()]
    rows.sort(key=lambda row: (-row["movies"], row["genre_a"], row["genre_b"]))
    return rows[:p["limit"]]


def q8_runtime_buckets(dataset, p):
    groups = defaultdict(list)
    for t, r in _movies(dataset, p["min_votes"]):
        minutes = t.runtime_minutes
        if minutes is None:
            continue
        bucket = next((low for low, high in ((0, 60), (60, 90), (90, 120), (120, 150))
                       if minutes < high), 150)
        groups[bucket].append(r.average_rating)
    return [{"bucket": b, "movies": len(v), "mean_rating": sum(v) / len(v)}
            for b, v in sorted(groups.items())]


ORACLES = {name: fn for name, fn in globals().items() if name.startswith("q") and callable(fn)}


def answer(query, dataset, params):
    return ORACLES[query.key](dataset, params)
