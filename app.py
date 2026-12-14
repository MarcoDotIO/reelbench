"""ReelBench dashboard.  Run:  streamlit run app.py

Query lab: run any catalog query on every engine, see the SQL and the
pipelines side by side, the timings, whether the answers agree, and each plan.
The other tabs show the saved benchmark, semantics probes and failover runs.
"""
import csv
import json
import time

import pandas as pd
import streamlit as st

from reelbench import compare, config, queries
from reelbench.bench import INDEX_OWNERS
from reelbench.engines import open_engine, supports

st.set_page_config(page_title="ReelBench", layout="wide")
LABELS = config.ENGINE_LABELS
ALL = list(config.ENGINES) + ["mongo_ref_alt"]


@st.cache_resource(show_spinner=False)
def connect(name):
    """One shared connection per engine; returns (engine, error message)."""
    try:
        engine = open_engine(name)
        engine.most_voted_title()  # fails fast if the data is not loaded
        return engine, None
    except Exception as error:
        return None, f"{type(error).__name__}: {error}"


def engines_available():
    found = {}
    for name in ALL:
        engine, _ = connect(name)
        if engine is not None:
            found[name] = engine
    return found


# ------------------------------------------------------------------ sidebar
with st.sidebar:
    st.header("Engines")
    for name in ALL:
        engine, error = connect(name)
        st.write(("✅ " if engine else "❌ ") + LABELS[name])
        if error:
            st.caption(error[:160])
    if st.button("Reconnect"):
        connect.clear()
        st.rerun()
    st.divider()
    st.header("Secondary indexes")
    st.caption("The same logical indexes on every engine: title, start year, "
               "genre and vote count. Primary keys always stay. Pick a configuration "
               "and click Apply; the radio button alone changes nothing.")
    choice = st.radio("Configuration", ["Indexed", "Primary keys only"], horizontal=True)
    if st.button("Apply to all engines"):
        with st.spinner("Building or dropping indexes..."):
            for name in INDEX_OWNERS:
                engine, _ = connect(name)
                if engine:
                    engine.set_indexes(choice == "Indexed")
        st.success(f"Applied: {choice.lower()}.")

st.title("ReelBench: one movie dataset, three database engines")
st.caption("SQLite · PostgreSQL · MongoDB, loaded from the same IMDb-format files "
           "and asked the same eight questions.")
lab, bench_tab, semantics_tab, failover_tab = st.tabs(
    ["Query lab", "Benchmark results", "Semantics probes", "Failover experiment"])

# ------------------------------------------------------------------ query lab
with lab:
    query = st.selectbox("Question", queries.QUERIES, format_func=lambda q: q.title)
    st.write(f"**{query.question}**  ·  topics: {', '.join(query.topics)}")

    overrides = {}
    columns = st.columns(max(1, len(query.defaults)))
    for column, (key, default) in zip(columns, query.defaults.items()):
        if isinstance(default, int):
            overrides[key] = int(column.number_input(key, value=default, step=1))
        else:
            text = column.text_input(key, value=default or "",
                                     placeholder="most-voted title" if default is None else "")
            overrides[key] = text or default
    try:
        params = query.params(overrides)
    except ValueError as error:
        st.error(str(error))
        st.stop()

    available = engines_available()
    chosen = st.multiselect("Engines", [n for n in ALL if n in available
                                        and supports(available[n], query)],
                            default=[n for n in ALL if n in available
                                     and supports(available[n], query)],
                            format_func=lambda n: LABELS[n])

    code_tabs = st.tabs(["SQL (SQLite & PostgreSQL)", "MongoDB referenced",
                         "MongoDB embedded"] + (["MongoDB ratings-first"] if query.has_alt else []))
    code_tabs[0].code(query.sql.strip(), language="sql")
    for tab, model in zip(code_tabs[1:], ["ref", "embed", "ref_alt"]):
        collection, pipeline = query.pipeline(params, model)
        tab.code(f"db.{collection}.aggregate(" +
                 json.dumps(pipeline, indent=2, ensure_ascii=False, default=str) + ")",
                 language="javascript")

    if st.button("Run on selected engines", type="primary") and chosen:
        if params.get("title_id", "") is None:
            params["title_id"] = available[chosen[0]].most_voted_title()
        results, summary = {}, []
        for name in chosen:
            engine = available[name]
            try:
                started = time.perf_counter()
                rows = engine.run(query, params)
                elapsed = (time.perf_counter() - started) * 1000
            except Exception as error:
                summary.append({"engine": LABELS[name], "ms": None, "rows": None,
                                "agrees with first engine": f"error: {error}"})
                continue
            results[name] = rows
            first = next(iter(results.values()))
            verdict = compare.compare(first, rows, query.columns)
            summary.append({"engine": LABELS[name], "ms": round(elapsed, 2), "rows": len(rows),
                            "agrees with first engine": "yes" if verdict.equal
                            else f"no: {verdict.detail}"})
        st.dataframe(pd.DataFrame(summary), hide_index=True, use_container_width=True)
        if results:
            first_name = next(iter(results))
            st.subheader(f"Rows ({LABELS[first_name]})")
            frame = pd.DataFrame(compare.as_tuples(results[first_name], query.columns),
                                 columns=query.columns)
            st.dataframe(frame, hide_index=True, use_container_width=True)
            st.subheader("Plans")
            for name in results:
                with st.expander(LABELS[name]):
                    plan = available[name].explain(query, params)
                    st.code(plan.text, language="text")
                    st.caption(f"indexes used: {', '.join(dict.fromkeys(plan.indexes)) or 'none'}"
                               f" · full scans: {', '.join(dict.fromkeys(plan.full_scans)) or 'none'}")

# ------------------------------------------------------------------ benchmark
with bench_tab:
    path = config.RESULTS_DIR / "bench.csv"
    if not path.is_file():
        st.info("No saved benchmark yet. Run `python -m reelbench bench --source data/synthetic`.")
    else:
        meta_path = config.RESULTS_DIR / "bench_meta.json"
        if meta_path.is_file():
            meta = json.loads(meta_path.read_text())
            st.caption(f"Run {meta.get('started')} · versions {meta.get('versions')} · "
                       f"dataset {meta.get('dataset', {}).get('titles', '?'):,} titles")
        for image in ("latency.png", "speedup.png", "models.png"):
            if (config.RESULTS_DIR / image).is_file():
                st.image(str(config.RESULTS_DIR / image))
        frame = pd.read_csv(path)
        st.subheader("All measurements")
        st.dataframe(frame, hide_index=True, use_container_width=True)
        plans = config.RESULTS_DIR / "plans.md"
        if plans.is_file():
            with st.expander("Every captured plan (plans.md)"):
                st.markdown(plans.read_text())

# ------------------------------------------------------------------ semantics
with semantics_tab:
    st.write("Small expressions on which the engines disagree. Each value was produced "
             "by running the expression on the live engine.")
    if st.button("Re-run probes now"):
        from reelbench.probe import run_probes, write_probes
        rows, collation = run_probes()
        write_probes(rows, collation)
    path = config.RESULTS_DIR / "semantics.csv"
    if path.is_file():
        with path.open() as handle:
            st.dataframe(pd.DataFrame(list(csv.DictReader(handle))), hide_index=True,
                         use_container_width=True)

# ------------------------------------------------------------------ failover
with failover_tab:
    st.write("A three-member MongoDB replica set; the primary is cut off from the other two "
             "while a client keeps writing to it. See `failover/README.md`.")
    path = config.RESULTS_DIR / "failover.csv"
    if (config.RESULTS_DIR / "failover.png").is_file():
        st.image(str(config.RESULTS_DIR / "failover.png"))
    if path.is_file():
        st.dataframe(pd.read_csv(path), hide_index=True, use_container_width=True)
    else:
        st.info("Run `python failover/experiment.py` to produce results/failover.csv.")
