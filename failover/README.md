# Failover experiment: what does `w:1` really promise?

The course's last unit covered replica sets, elections and failover. This
experiment measures the cost of a write concern choice directly, by causing
the failure that write concerns exist for.

## What it does

`docker-compose.yml` starts three `mongod` processes (`m1`, `m2`, `m3`) in
one replica set on a private Docker network. No ports are published. The
election timeout is 2 s, and `m1` has priority 2 so it becomes primary again
after each trial.

Each trial of `experiment.py`:

1. starts a client **inside m1's container** that inserts `{_id: 1}`,
   `{_id: 2}`, … as fast as it can with the chosen write concern, and logs
   which ids were acknowledged;
2. starts a replica-set-aware client inside `m2` (to measure how long writes
   were unavailable) and a watcher that logs when `m2` learns of a new primary;
3. after 3 s, runs `docker network disconnect reelfail_rs rf-m1`. `m1` can
   still talk to its local client but not to the other members;
4. keeps the partition for 8 s, then reconnects `m1`;
5. waits until all three members agree again (a `w: 3` write succeeds), and
   reads the surviving ids with read concern `majority`.

An id that was **acknowledged** but **not present** afterwards is a lost
write: the client was told it was saved, and it was not.

## Run it

```bash
python failover/experiment.py --trials 3      # about 2 minutes per trial
python -m reelbench report                    # draws results/failover.png
```

The script removes its containers and volumes when it finishes (`--keep`
leaves them running for inspection; then `docker compose -p reelfail -f
failover/docker-compose.yml down -v`).

## Columns in `results/failover.csv`

| column | meaning |
|---|---|
| `acknowledged` | inserts the isolated primary's client saw succeed |
| `acknowledged_lost` | acknowledged ids missing after the partition healed |
| `errors` | inserts that returned an error |
| `unacknowledged_but_present` | errors whose document survived anyway (an error does not prove the write failed) |
| `election_s` | time from the partition until `m2` saw a new primary |
| `stale_primary_s` | how long isolated `m1` kept acknowledging writes after the cut |
| `client_write_gap_s` | longest gap between successful writes for the replica-set-aware client |
| `rollback_files_created` | new files under `/data/db/rollback` on `m1` |
