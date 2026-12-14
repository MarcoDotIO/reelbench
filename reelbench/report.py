"""Charts for the paper, drawn from results/bench.csv (and results/failover.csv).

Figure choices:
* latency.png  - heatmap of median latency, queries x (engine, config); one
                 sequential blue ramp on a log scale, every cell labelled.
* speedup.png  - heatmap of baseline / indexed time; diverging red-gray-blue
                 centred on 1x (no change).
* models.png   - MongoDB referenced vs. embedded vs. ratings-first pipelines,
                 grouped bars on a log axis with value labels.
"""
import csv
import math
from pathlib import Path

import matplotlib
import matplotlib.ticker

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.colors import LinearSegmentedColormap, ListedColormap, LogNorm, TwoSlopeNorm  # noqa: E402

from . import config, queries  # noqa: E402

TEXT = "#191919"
TEXT_2 = "#666666"
GRID = "#e6e6e6"
BLUE_RAMP = ["#cce3fd", "#b6d5f8", "#9dc8f7", "#84b9f3", "#6aabf1", "#519ced", "#338ced",
             "#257de0", "#2370cd", "#1b64be", "#1757ac", "#0f4a96", "#0e3d7e"]
RED_ARM = ["#b8292a", "#dc3c3d", "#ec4647", "#f39a9a"]
BLUE_ARM = ["#9dc8f7", "#338ced", "#1b64be", "#0e3d7e"]
NEUTRAL = "#efefef"
SERIES = ["#257de0", "#f47230", "#00b894"]  # categorical slots 1-3 (validated all-pairs)

ENGINE_ORDER = ["sqlite", "postgres", "mongo_ref", "mongo_embed"]
SHORT = {"sqlite": "SQLite", "postgres": "PostgreSQL", "mongo_ref": "Mongo ref",
         "mongo_embed": "Mongo embed", "mongo_ref_alt": "Mongo ref,\nratings first"}

plt.rcParams.update({
    "font.family": "DejaVu Sans", "font.size": 9, "text.color": TEXT,
    "axes.labelcolor": TEXT_2, "xtick.color": TEXT_2, "ytick.color": TEXT_2,
    "axes.edgecolor": GRID, "figure.dpi": 150, "savefig.dpi": 200,
    "savefig.bbox": "tight", "axes.titleweight": "bold", "axes.titlesize": 10,
})


def read_bench(path=None):
    path = Path(path or config.RESULTS_DIR / "bench.csv")
    with path.open() as handle:
        rows = list(csv.DictReader(handle))
    for row in rows:
        row["median_ms"] = float(row["median_ms"])
    return rows


def _lookup(rows):
    return {(r["config"], r["query"], r["engine"]): r["median_ms"] for r in rows}


def _query_labels():
    return [q.title.split(" ", 1)[0] + "  " + q.title.split(" ", 1)[1] for q in queries.QUERIES]


def _fmt_ms(ms):
    if ms >= 999.5:
        return f"{ms / 1000:.1f} s"
    if ms >= 9.95:
        return f"{ms:.0f}"
    if ms >= 0.995:
        return f"{ms:.1f}"
    return f"{ms:.2f}"


def _ink_for(rgba):
    r, g, b = rgba[:3]
    luminance = 0.2126 * r + 0.7152 * g + 0.0722 * b
    return "white" if luminance < 0.5 else TEXT


def latency_heatmap(rows, out):
    times = _lookup(rows)
    columns = [(c, e) for c in ("baseline", "indexed") for e in ENGINE_ORDER]
    keys = [q.key for q in queries.QUERIES]
    grid = [[times.get((c, k, e), math.nan) for c, e in columns] for k in keys]
    values = [v for row in grid for v in row if not math.isnan(v)]
    norm = LogNorm(vmin=max(min(values), 0.01), vmax=max(values))
    cmap = ListedColormap(BLUE_RAMP)
    fig, ax = plt.subplots(figsize=(8.6, 4.4))
    image = ax.imshow(grid, cmap=cmap, norm=norm, aspect="auto")
    for i, row in enumerate(grid):
        for j, value in enumerate(row):
            if not math.isnan(value):
                ax.text(j, i, _fmt_ms(value), ha="center", va="center", fontsize=8,
                        color=_ink_for(cmap(norm(value))))
    ax.set_xticks(range(len(columns)), [SHORT[e] for _, e in columns], fontsize=8)
    ax.set_yticks(range(len(keys)), _query_labels())
    ax.tick_params(length=0)
    ax.xaxis.tick_top()
    for spine in ax.spines.values():
        spine.set_visible(False)
    ax.axvline(3.5, color="white", linewidth=4)
    ax.text(1.5, -1.25, "Primary keys only", ha="center", fontsize=9, fontweight="bold")
    ax.text(5.5, -1.25, "With secondary indexes", ha="center", fontsize=9, fontweight="bold")
    bar = fig.colorbar(image, ax=ax, fraction=0.03, pad=0.02)
    bar.set_label("median latency, ms (log scale)")
    bar.outline.set_visible(False)
    fig.suptitle("Median query latency by engine and index configuration (ms)",
                 x=0.02, ha="left", y=1.06, fontweight="bold")
    fig.text(0.02, -0.02, "Wall-clock time seen by a Python client, median of repeated "
             "warm runs. 1,000,000 synthetic IMDb-format titles. Lower is better.",
             fontsize=7.5, color=TEXT_2)
    fig.savefig(out)
    plt.close(fig)


def speedup_heatmap(rows, out):
    times = _lookup(rows)
    # Where the indexed plan used no secondary index, the plan did not change and
    # any difference is run-to-run noise; those cells are shown as "same plan".
    same_plan = {(r["query"], r["engine"]) for r in rows
                 if r["config"] == "indexed" and r["secondary_index"] == "False"}
    keys = [q.key for q in queries.QUERIES]
    grid = []
    for key in keys:
        line = []
        for engine in ENGINE_ORDER:
            before, after = times.get(("baseline", key, engine)), times.get(("indexed", key, engine))
            if (key, engine) in same_plan:
                line.append(1.0)
            else:
                line.append(before / after if before and after else math.nan)
        grid.append(line)
    logs = [[math.log10(v) if not math.isnan(v) else math.nan for v in row] for row in grid]
    finite = [abs(v) for row in logs for v in row if not math.isnan(v)]
    limit = max(max(finite), 0.5)
    cmap = LinearSegmentedColormap.from_list(
        "diverging", RED_ARM + [NEUTRAL] + BLUE_ARM)
    norm = TwoSlopeNorm(vmin=-limit, vcenter=0, vmax=limit)
    fig, ax = plt.subplots(figsize=(6.4, 4.2))
    image = ax.imshow(logs, cmap=cmap, norm=norm, aspect="auto")
    for i, row in enumerate(grid):
        for j, value in enumerate(row):
            if (keys[i], ENGINE_ORDER[j]) in same_plan:
                ax.text(j, i, "same plan", ha="center", va="center", fontsize=7.5,
                        color=TEXT_2, style="italic")
            elif not math.isnan(value):
                label = f"{value:.0f}x" if value >= 10 else f"{value:.1f}x"
                ax.text(j, i, label, ha="center", va="center", fontsize=8,
                        color=_ink_for(cmap(norm(logs[i][j]))))
    ax.set_xticks(range(len(ENGINE_ORDER)), [SHORT[e] for e in ENGINE_ORDER], fontsize=8)
    ax.set_yticks(range(len(keys)), _query_labels())
    ax.tick_params(length=0)
    ax.xaxis.tick_top()
    for spine in ax.spines.values():
        spine.set_visible(False)
    bar = fig.colorbar(image, ax=ax, fraction=0.04, pad=0.02)
    ticks = [t for t in (-2, -1, 0, 1, 2, 3) if -limit <= t <= limit]
    bar.set_ticks(ticks, labels=[f"{10 ** t:g}x" for t in ticks])
    bar.set_label("baseline time / indexed time (log scale)")
    bar.outline.set_visible(False)
    fig.suptitle("Speed-up from adding the same secondary indexes on every engine",
                 x=0.02, ha="left", y=1.04, fontweight="bold")
    fig.text(0.02, -0.03, "Blue: faster with indexes. Red: slower. \"same plan\": the "
             "indexed plan used no secondary index, so the plan did not change.",
             fontsize=7.5, color=TEXT_2)
    fig.savefig(out)
    plt.close(fig)


def models_bars(rows, out, config_name="indexed"):
    times = _lookup(rows)
    engines = ["mongo_ref", "mongo_embed", "mongo_ref_alt"]
    keys = [q.key for q in queries.QUERIES]
    labels = _query_labels()
    fig, ax = plt.subplots(figsize=(7.6, 5.0))
    height = 0.26
    for s, engine in enumerate(engines):
        ys, xs = [], []
        for i, key in enumerate(keys):
            value = times.get((config_name, key, engine))
            if value:
                ys.append(i + (s - 1) * height)
                xs.append(value)
        ax.barh(ys, xs, height=height - 0.04, color=SERIES[s], label=SHORT[engine]
                .replace("\n", " "), zorder=2)
        for y, x in zip(ys, xs):
            ax.text(x * 1.08, y, _fmt_ms(x) + ("" if x >= 1000 else " ms"), va="center",
                    fontsize=7, color=TEXT)
    ax.set_xscale("log")
    ax.set_yticks(range(len(keys)), labels)
    ax.invert_yaxis()
    ax.grid(axis="x", color=GRID, zorder=0)
    ax.set_xlabel("median latency, ms (log scale)")
    ax.tick_params(length=0)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    xmax = max(v for (c, _, e), v in times.items() if c == config_name and e in engines)
    ax.set_xlim(right=xmax * 4)
    ax.legend(loc="lower center", bbox_to_anchor=(0.45, 1.0), ncol=3, frameon=False,
              fontsize=8)
    fig.suptitle("MongoDB: the same questions on two document models (indexed)",
                 x=0.02, ha="left", y=1.02, fontweight="bold")
    fig.text(0.02, -0.02, "Referenced: titles and ratings joined with $lookup. Embedded: "
             "rating stored inside each title. Ratings first: the referenced\npipeline "
             "rewritten to start from the vote-count filter on ratings (Q3, Q4 only).",
             fontsize=7.5, color=TEXT_2)
    fig.savefig(out)
    plt.close(fig)


def failover_bars(path, out):
    with Path(path).open() as handle:
        rows = list(csv.DictReader(handle))
    if not rows:
        return None
    concerns = list(dict.fromkeys(r["write_concern"] for r in rows))
    acked = [sum(int(r["acknowledged"]) for r in rows if r["write_concern"] == c)
             for c in concerns]
    lost = [sum(int(r["acknowledged_lost"]) for r in rows if r["write_concern"] == c)
            for c in concerns]
    trials = len(rows) // max(1, len(concerns))
    fig, ax = plt.subplots(figsize=(6.4, 2.3))
    ys = list(range(len(concerns)))
    ax.barh(ys, acked, color="#b6d5f8", height=0.55, label="acknowledged to the client",
            zorder=2)
    ax.barh(ys, lost, color="#dc3c3d", height=0.55,
            label="acknowledged, then rolled back (lost)", zorder=3)
    for y, total, gone in zip(ys, acked, lost):
        share = f" ({gone / total:.0%})" if total else ""
        ax.text(total + max(acked) * 0.015, y, f"{gone:,} of {total:,} lost{share}",
                va="center", fontsize=8)
    ax.set_yticks(ys, concerns)
    ax.invert_yaxis()
    ax.grid(axis="x", color=GRID, zorder=0)
    ax.set_xlim(right=max(acked) * 1.45)
    ax.set_xlabel(f"writes to the isolated primary's client, summed over {trials} trials")
    ax.xaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:,.0f}"))
    ax.tick_params(length=0)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.legend(loc="lower center", bbox_to_anchor=(0.45, 1.0), ncol=2, frameon=False,
              fontsize=8)
    fig.suptitle("Acknowledged writes lost when a partitioned MongoDB primary rolls back",
                 x=0.02, ha="left", y=1.13, fontweight="bold")
    fig.savefig(out)
    plt.close(fig)
    return out


def make_charts(results_dir=None):
    results_dir = Path(results_dir or config.RESULTS_DIR)
    rows = read_bench(results_dir / "bench.csv")
    written = []
    for name, fn in (("latency.png", latency_heatmap), ("speedup.png", speedup_heatmap),
                     ("models.png", models_bars)):
        fn(rows, results_dir / name)
        written.append(results_dir / name)
    failover = results_dir / "failover.csv"
    if failover.is_file() and failover_bars(failover, results_dir / "failover.png"):
        written.append(results_dir / "failover.png")
    return written
