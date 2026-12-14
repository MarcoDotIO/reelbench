# Prefix predicates and index use

Prefix `The Last Sam`; every engine has a b-tree index on `primary_title`. Plans and match counts come from the live engines.

| Engine | Predicate | Matches | Access path | Median ms |
|---|---|---|---|---|
| SQLite | `LIKE 'The Last Sam%'` | 219 | SCAN titles | 61.73 |
| SQLite | `GLOB 'The Last Sam*'` | 219 | SEARCH titles USING INDEX titles_primary_title (primary_title>? AND primary_title<?) | 0.14 |
| SQLite | `range >= lo AND < hi` | 219 | SEARCH titles USING INDEX titles_primary_title (primary_title>? AND primary_title<?) | 0.13 |
| PostgreSQL | `LIKE 'The Last Sam%' (C column)` | 219 | Index Scan using titles_primary_title on titles | 0.35 |
| PostgreSQL | `ILIKE 'The Last Sam%'` | 219 | Parallel Seq Scan on titles | 57.66 |
| PostgreSQL | `LIKE under COLLATE "en_US.utf8"` | 219 | Index Scan using titles_primary_title on titles | 0.35 |
| PostgreSQL | `range >= lo AND < hi (C column)` | 219 | Index Scan using titles_primary_title on titles | 0.31 |
| PostgreSQL | `range under COLLATE "en_US.utf8"` | 219 | Parallel Seq Scan on titles | 49.62 |
| MongoDB | `{$regex: '^The Last Sam'}` | 219 | PROJECTION_SIMPLE <- FETCH <- IXSCAN primary_title_1 (keys examined 220, docs examined 219) | 0.97 |
| MongoDB | `{$regex: '^The Last Sam', $options: 'i'}` | 219 | PROJECTION_SIMPLE <- FETCH <- IXSCAN primary_title_1 (keys examined 990,150, docs examined 219) | 594.96 |
| MongoDB | `{$regex: 'Last Sam'} (unanchored)` | 522 | PROJECTION_SIMPLE <- FETCH <- IXSCAN primary_title_1 (keys examined 990,150, docs examined 522) | 598.32 |
| MongoDB | `range {$gte: lo, $lt: hi}` | 219 | PROJECTION_SIMPLE <- FETCH <- IXSCAN primary_title_1 (keys examined 219, docs examined 219) | 1.18 |

## Collation changes the answer

PostgreSQL range ['a', 'b') on `primary_title`: **4,103** rows in byte order (C) versus **124,412** under en_US.utf8. Examples matched only under en_US: `A Train in Tokyo`, `A Comet in Lagos`, `A Heart in Cairo`.
