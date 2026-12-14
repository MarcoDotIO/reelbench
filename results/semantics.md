# Semantics probes

PostgreSQL database collation during this run: `en_US.UTF-8`.

| Expression | SQLite | PostgreSQL | MongoDB | Why it matters |
|---|---|---|---|---|
| 7 / 2 | 3 | 3 | 3.5 (float) | SQL divides integers as integers; $divide always returns a fraction. |
| 1 / 0 | NULL | error: DivisionByZero | error: BadValue | SQLite returns NULL where the others raise an error. |
| round(2.5) | 3.0 (float) | 3 (numeric) | 2.0 (float) | MongoDB rounds half to even; SQL rounds half away from zero. |
| round(2.5) as double precision | 3.0 (float) | 2.0 (float) | 2.0 (float) | PostgreSQL rounds float8 and numeric differently. |
| round(0.125, 2) | 0.13 (float) | 0.13 (numeric) | 0.12 (float) | 0.125 is exact in binary, so the tie rule alone decides the answer. |
| NULL = NULL | NULL | NULL | true | SQL's three-valued logic says unknown; MongoDB treats null as a value. |
| NULLs in ascending sort | 'first' | 'last' | 'first' | PostgreSQL puts NULLs last by default; SQLite and MongoDB put them first. |
| SUM over zero rows | NULL | NULL | (no document) | SQL returns one NULL row; a $group over nothing returns no document. |
| 'ABC' LIKE 'abc' | 1 | false | false | SQLite's LIKE ignores ASCII case, which also stops it using a plain index. |
| 'Banana' < 'apple' | 1 | false | true | Byte order puts upper case first; a locale collation (en_US) does not. |
| 'Banana' < 'apple' COLLATE "C" | 1 | true | true | Pinning the C collation makes PostgreSQL agree with the others. |
| '1' > 9 (text vs. number) | 1 | false | true | SQLite and MongoDB rank all text above all numbers; PostgreSQL casts the text. |
| bigint max + 1 | 9.223372036854776e+18 (float) | error: NumericValueOutOfRange | 9.223372036854776e+18 (float) | Overflow: SQLite and MongoDB silently switch to floating point; PostgreSQL raises an error. |
| upper('straße') | 'STRAßE' | 'STRAßE' | 'STRAßE' | All three agree here: none applies full Unicode case mapping (ß -> SS). |
