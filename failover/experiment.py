"""Failover experiment: how many *acknowledged* writes does a partition lose?

Setup: a three-member replica set (m1 preferred primary, m2, m3) with a
2-second election timeout. In each trial:

1. A client inside m1's container writes numbered documents to m1 as fast as
   it can, with the chosen write concern, and logs every acknowledgement.
   A second client inside m2 writes through the normal replica-set
   connection string, so it shows how long writes were unavailable.
2. After a few seconds m1 is disconnected from the others' network. m1 can
   still reach its local client, so it keeps acknowledging w:1 writes until
   it notices it has lost the majority and steps down. Meanwhile m2/m3
   elect a new primary.
3. The partition heals. m1 rejoins, finds its newest writes were never
   replicated, and rolls them back.
4. We read which ids survived on the new majority and compare with the ids
   the client was told were written.

Run from the repository root (needs Docker; about two minutes per trial):
    python failover/experiment.py --trials 3
Writes results/failover.csv and results/failover.json.
"""
import argparse
import csv
import json
import subprocess
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
COMPOSE = ["docker", "compose", "-p", "reelfail", "-f", str(HERE / "docker-compose.yml")]
NETWORK = "reelfail_rs"
RS_URI = "mongodb://m1:27017,m2:27017,m3:27017/lab?replicaSet=rs0&serverSelectionTimeoutMS=2000"
# The replica-set-aware client gets a socket timeout and fast monitoring. With
# the driver defaults (no socket timeout) an insert that was in flight to the
# isolated primary can hang until the partition heals.
RS_CLIENT_URI = RS_URI + "&socketTimeoutMS=1500&heartbeatFrequencyMS=500"
CONCERNS = {"w:1": "{w: 1}", "w:majority": "{w: 'majority', wtimeout: 1000}"}

WRITER = r"""
const coll = db.getSiblingDB('lab').getCollection('%(collection)s');
const end = Date.now() + %(duration_ms)d;
let i = 0;
while (Date.now() < end) {
  i += 1;
  try {
    coll.insertOne({_id: i}, {writeConcern: %(concern)s});
    print('A ' + i + ' ' + Date.now());
  } catch (e) {
    print('E ' + i + ' ' + Date.now() + ' ' + (e.codeName || e.name));
    sleep(25);
  }
}
"""


WATCHER = r"""
const end = Date.now() + %(duration_ms)d;
let last = null;
while (Date.now() < end) {
  let primary;
  try { primary = db.hello().primary || 'none'; } catch (e) { primary = 'error'; }
  if (primary !== last) { print('P ' + Date.now() + ' ' + primary); last = primary; }
  sleep(50);
}
"""


def sh(*args, check=True, timeout=60):
    return subprocess.run(args, check=check, capture_output=True, text=True, timeout=timeout)


def mongosh(container, script, uri="mongodb://localhost:27017/?directConnection=true",
            check=True, timeout=60):
    result = sh("docker", "exec", container, "mongosh", "--quiet", uri, "--eval", script,
                check=False, timeout=timeout)
    if check and result.returncode != 0:
        raise RuntimeError(f"{container}: {result.stderr.strip() or result.stdout.strip()}")
    return result.stdout.strip()


def wait_for(predicate, what, timeout=90, interval=0.5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if predicate():
                return
        except (RuntimeError, subprocess.TimeoutExpired):
            pass
        time.sleep(interval)
    raise TimeoutError(f"timed out waiting for {what}")


def member_states():
    out = mongosh("rf-m2", "print(JSON.stringify(rs.status().members.map("
                           "m => [m.name, m.stateStr, m.health, m.electionDate || null])))")
    return json.loads(out.splitlines()[-1])


def start_cluster():
    sh(*COMPOSE, "up", "-d", timeout=180)
    for member in ("rf-m1", "rf-m2", "rf-m3"):
        wait_for(lambda m=member: mongosh(m, "db.adminCommand('ping').ok") == "1", f"{member} up")
    config = ("{_id: 'rs0', members: [{_id: 0, host: 'm1:27017', priority: 2},"
              " {_id: 1, host: 'm2:27017'}, {_id: 2, host: 'm3:27017'}],"
              " settings: {electionTimeoutMillis: 2000, heartbeatIntervalMillis: 500}}")
    mongosh("rf-m1", f"try {{ rs.status() }} catch (e) {{ rs.initiate({config}) }}")
    wait_until_healthy()


def wait_until_healthy():
    """All three members up, m1 primary again, and everyone caught up (w: 3 succeeds)."""
    def healthy():
        states = {name: state for name, state, health, _ in member_states() if health == 1}
        return states.get("m1:27017") == "PRIMARY" and len(states) == 3 and all(
            s in ("PRIMARY", "SECONDARY") for s in states.values())
    wait_for(healthy, "m1 primary with two healthy secondaries", timeout=120)
    wait_for(lambda: mongosh("rf-m1", "db.getSiblingDB('lab').probe.insertOne({}, "
                             "{writeConcern: {w: 3, wtimeout: 2000}}).acknowledged") == "true",
             "full replication", timeout=60)


def rollback_files():
    out = sh("docker", "exec", "rf-m1", "sh", "-c",
             "find /data/db/rollback -name '*.bson' 2>/dev/null | wc -l", check=False).stdout
    return int(out.strip() or 0)


def start_writer(container, collection, concern, duration_ms, uri=None, script=None):
    script = (script or WRITER) % {"collection": collection, "concern": concern,
                                   "duration_ms": duration_ms}
    args = ["docker", "exec", container, "mongosh", "--quiet",
            uri or "mongodb://localhost:27017/?directConnection=true", "--eval", script]
    return subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


def parse(output):
    acked, errors, ack_times = set(), {}, []
    for line in output.splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[0] == "A":
            acked.add(int(parts[1]))
            ack_times.append(int(parts[2]))
        elif len(parts) >= 3 and parts[0] == "E":
            errors[int(parts[1])] = parts[3] if len(parts) > 3 else "?"
    return acked, errors, ack_times


def surviving_ids(collection):
    script = (f"print(JSON.stringify(db.getSiblingDB('lab').getCollection('{collection}')"
              ".find({}, {_id: 1}).readConcern('majority').toArray().map(d => d._id)))")
    return set(json.loads(mongosh("rf-m2", script, uri=RS_URI).splitlines()[-1]))


def trial(concern_name, before_s=3.0, partition_s=8.0, after_s=4.0):
    concern = CONCERNS[concern_name]
    for name in ("events", "events_rs"):
        mongosh("rf-m1", f"db.getSiblingDB('lab').getCollection('{name}').drop()")
    rollbacks_before = rollback_files()
    duration_ms = int((before_s + partition_s + after_s) * 1000)
    direct = start_writer("rf-m1", "events", concern, duration_ms)
    aware = start_writer("rf-m2", "events_rs", CONCERNS["w:majority"], duration_ms,
                         uri=RS_CLIENT_URI)
    watcher = start_writer("rf-m2", "", "", duration_ms, script=WATCHER)  # m2's view
    time.sleep(before_s)
    partitioned_at = time.time()
    sh("docker", "network", "disconnect", NETWORK, "rf-m1")
    time.sleep(partition_s)
    sh("docker", "network", "connect", "--alias", "m1", NETWORK, "rf-m1")
    healed_at = time.time()
    direct_out, _ = direct.communicate(timeout=120)
    aware_out, _ = aware.communicate(timeout=120)
    watcher_out, _ = watcher.communicate(timeout=120)
    wait_until_healthy()

    acked, errors, direct_times = parse(direct_out)
    # How long the isolated m1 kept acknowledging writes after it was cut off.
    late = [t / 1000 for t in direct_times if partitioned_at < t / 1000 < healed_at]
    stale_primary_s = round(max(late) - partitioned_at, 2) if late else 0.0
    survivors = surviving_ids("events")
    aware_acked, _, aware_times = parse(aware_out)
    gaps = [b - a for a, b in zip(aware_times, aware_times[1:])]
    # First moment m2 saw a primary other than m1 after the partition began.
    new_primary, election_s = "none", None
    for line in watcher_out.splitlines():
        parts = line.split()
        if (len(parts) == 3 and parts[0] == "P" and parts[2] in ("m2:27017", "m3:27017")
                and int(parts[1]) / 1000 > partitioned_at):
            new_primary, election_s = parts[2], round(int(parts[1]) / 1000 - partitioned_at, 2)
            break
    return {
        "write_concern": concern_name,
        "acknowledged": len(acked),
        "acknowledged_lost": len(acked - survivors),
        "errors": len(errors),
        "unacknowledged_but_present": len(set(errors) & survivors),
        "new_primary": new_primary,
        "election_s": election_s,
        "stale_primary_s": stale_primary_s,
        "client_write_gap_s": round(max(gaps) / 1000, 2) if gaps else None,
        "rs_client_acknowledged": len(aware_acked),
        "rollback_files_created": rollback_files() - rollbacks_before,
        "partition_s": round(healed_at - partitioned_at, 2),
        "error_kinds": sorted(set(errors.values())),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--trials", type=int, default=3)
    parser.add_argument("--keep", action="store_true", help="leave the containers running")
    parser.add_argument("--out", type=Path, default=ROOT / "results")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    rows = []
    try:
        print("starting replica set ...")
        start_cluster()
        for number in range(1, args.trials + 1):
            for concern in CONCERNS:
                result = trial(concern)
                result["trial"] = number
                rows.append(result)
                print(json.dumps(result))
    finally:
        if not args.keep:
            sh(*COMPOSE, "down", "-v", check=False, timeout=180)
    fields = ["write_concern", "trial", "acknowledged", "acknowledged_lost", "errors",
              "unacknowledged_but_present", "new_primary", "election_s", "stale_primary_s", "client_write_gap_s",
              "rs_client_acknowledged", "rollback_files_created", "partition_s"]
    with (args.out / "failover.csv").open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    (args.out / "failover.json").write_text(json.dumps(rows, indent=2) + "\n")
    print(f"wrote {args.out / 'failover.csv'}")


if __name__ == "__main__":
    main()
