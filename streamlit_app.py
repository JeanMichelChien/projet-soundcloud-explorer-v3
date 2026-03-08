from __future__ import annotations

import traceback

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

from app_core import (
    AppConfig,
    determine_effective_mode,
    estimate_scrape_requests,
    render_graph_html,
    run_analysis,
    save_graph_html,
)


st.set_page_config(page_title="SoundCloud Liked Artists Explorer", layout="wide")
st.title("SoundCloud Liked Artists Explorer")
st.caption(
    "Turn likes into discovery. This app builds a graph from your SoundCloud profile, highlights "
    "artists you already know, and ranks new artists by shared audience overlap."
)

defaults = AppConfig()

with st.sidebar:
    st.header("Controls")
    profile = st.text_input("Profile", value=defaults.profile)
    data_mode = st.selectbox("Data mode", ["auto", "cache", "scrape"], index=["auto", "cache", "scrape"].index(defaults.data_mode))
    graph_scope_mode = st.selectbox(
        "Graph scope",
        ["focused", "all"],
        index=["focused", "all"].index(defaults.graph_scope_mode),
    )
    max_seed_artists = int(
        st.number_input("Max seed artists", min_value=1, max_value=5000, value=int(defaults.max_seed_artists), step=1)
    )
    max_discover = int(
        st.number_input("Max discover", min_value=1, max_value=50000, value=int(defaults.max_discover), step=10)
    )
    max_known = int(
        st.number_input("Max known", min_value=1, max_value=50000, value=int(defaults.max_known), step=10)
    )

    st.divider()
    st.subheader("Scrape Guard")
    preview_cfg = AppConfig(
        profile=profile.strip() or defaults.profile,
        data_mode=data_mode,
        graph_scope_mode=graph_scope_mode,
        max_seed_artists=max_seed_artists,
        max_discover=max_discover,
        max_known=max_known,
    )
    effective_mode_preview = determine_effective_mode(preview_cfg)
    st.caption(f"Effective mode: `{effective_mode_preview}`")

    expected_calls = estimate_scrape_requests(preview_cfg)
    if effective_mode_preview == "scrape":
        st.warning(
            "Scrape mode will call SoundCloud endpoints and can be heavy for large seed counts. "
            f"Estimated minimum request volume: ~{expected_calls} requests."
        )
    confirm_scrape = st.checkbox("I confirm network scraping", value=False)
    all_mode_confirm_heavy = st.checkbox("Confirm heavy all-mode render", value=False)

    run_clicked = st.button("Run analysis", type="primary", use_container_width=True)


def make_config() -> AppConfig:
    return AppConfig(
        profile=profile.strip() or defaults.profile,
        default_cache_profile=defaults.default_cache_profile,
        data_mode=data_mode,
        graph_scope_mode=graph_scope_mode,
        max_seed_artists=max_seed_artists,
        max_discover=max_discover,
        max_known=max_known,
        allow_scrape=confirm_scrape,
        all_mode_confirm_heavy=all_mode_confirm_heavy,
    )


if run_clicked:
    cfg = make_config()
    try:
        with st.spinner("Running analysis..."):
            result = run_analysis(cfg)
            graph_html = render_graph_html(result, cfg)
            save_graph_html(graph_html, cfg.graph_output_path)

        st.session_state["analysis_result"] = result
        st.session_state["graph_html"] = graph_html
        st.success(
            f"Analysis complete. Mode: {result.effective_mode} | "
            f"Rendered graph: {result.graph_rendered_nodes:,} nodes / {result.graph_rendered_edges:,} edges"
        )
    except Exception as exc:
        st.error(f"Analysis failed: {exc}")
        with st.expander("Show traceback"):
            st.code(traceback.format_exc(), language="text")


result = st.session_state.get("analysis_result")
graph_html = st.session_state.get("graph_html")

if result is None or graph_html is None:
    st.info("Configure settings in the sidebar, then click `Run analysis`.")
    st.stop()

metric_cols = st.columns(5)
metric_cols[0].metric("Seed artists", result.metrics["seed"])
metric_cols[1].metric("Known artists", result.metrics["known"])
metric_cols[2].metric("Artists to discover", result.metrics["discover"])
metric_cols[3].metric("Nodes", f"{result.metrics['nodes']:,}")
metric_cols[4].metric("Edges", f"{result.metrics['edges']:,}")

st.caption(
    f"Scope: `{result.config.graph_scope_mode}` | Sampling note: {result.graph_sampling_note} | "
    f"Seed cache used: `{result.cache_path_used.name}`"
)

table_col1, table_col2 = st.columns(2)

with table_col1:
    st.subheader("Known Artists (ranked)")
    known_df = pd.DataFrame(result.known_ranked)
    if known_df.empty:
        st.caption("No known artists found in second-degree data.")
    else:
        known_df["seed_names"] = known_df["seed_names"].apply(lambda xs: ", ".join(xs[:8]))
        st.dataframe(
            known_df[["username", "seed_count", "seed_names", "permalink_url"]],
            use_container_width=True,
            hide_index=True,
        )

with table_col2:
    st.subheader("Artists to Discover (ranked)")
    discover_df = pd.DataFrame(result.artists_to_discover_ranked)
    if discover_df.empty:
        st.caption("No artists to discover found.")
    else:
        discover_df["seed_names"] = discover_df["seed_names"].apply(lambda xs: ", ".join(xs[:8]))
        st.dataframe(
            discover_df[["username", "seed_count", "seed_names", "permalink_url"]],
            use_container_width=True,
            hide_index=True,
        )

st.subheader("Interactive Graph")
components.html(graph_html, height=820, scrolling=True)

download_col1, download_col2 = st.columns(2)
with download_col1:
    st.download_button(
        label="Download liked_artist_graph.html",
        data=graph_html.encode("utf-8"),
        file_name="liked_artist_graph.html",
        mime="text/html",
        use_container_width=True,
    )
with download_col2:
    st.download_button(
        label="Download artists_to_discover.txt",
        data=result.discover_text.encode("utf-8"),
        file_name="artists_to_discover.txt",
        mime="text/plain",
        use_container_width=True,
    )
