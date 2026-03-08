# SoundCloud Liked Artists Explorer

Discover artists from a SoundCloud profile by building a 2-hop like graph:

- `seed artists`: artists directly liked by the target profile.
- `known artists`: artists already liked by the target profile, also liked by seed artists.
- `artists to discover`: artists liked by seed artists, but not by the target profile.

This repo now supports both:

- notebook workflow: `soundcloud_liked_artists.ipynb`
- Streamlit app: `streamlit_app.py`

Architecture diagram: [docs/architecture.md](docs/architecture.md)

## Setup

```bash
cd "projet soundcloud explorer v3"
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -U pip
python -m pip install -r requirements.txt
```

## Run The Streamlit App

```bash
source .venv/bin/activate
streamlit run streamlit_app.py
```

Sidebar controls (v1):

- `profile`
- `data_mode` (`auto` / `cache` / `scrape`)
- `graph_scope_mode` (`focused` / `all`)
- `max_seed_artists`
- `max_discover`
- `max_known`
- scrape confirmation guard
- all-mode heavy-render confirmation

Main panels:

- metrics (`seed`, `known`, `discover`, nodes, edges)
- ranked known/discover tables (multi-seed-supported artists first)
- embedded interactive graph (PyVis + `graph_ui_template.py`)
- downloads for `liked_artist_graph.html` and `artists_to_discover.txt`

## Data Modes

- `auto`: cache for default profile (`luigi28000`), scrape otherwise.
- `cache`: cache only (no network calls).
- `scrape`: live fetch, then cache update.

Guard behavior:

- scrape is blocked unless explicit confirmation is enabled in the app.

## Notebook Flow

1. First-degree fetch (`liked_artists.json`)
2. Second-degree seed expansion (`seed_artist_likes_cache.json`)
3. Ranking (`artists_to_discover_ranked`, known overlap)
4. Graph filtering (`focused`/`all`) + HTML export

## Graph Scope

- `focused` (default): sampled/capped for browser performance.
- `all`: include all seed + known + discover nodes.

Heavy guard:

- if all-mode exceeds thresholds, graph generation is blocked unless explicitly confirmed.

## Output Files

- `liked_artists.json`
- `seed_artist_likes_cache.json`
- `artists_to_discover.txt`
- `liked_artist_graph.html`

## Cache In GitHub (v1)

For v1 simplicity, full cache files are kept in the repository:

- `liked_artists.json`
- `seed_artist_likes_cache.json`

No SoundCloud API secret is stored. The `client_id` is resolved at runtime from SoundCloud web assets.

## Deploy On Streamlit Community Cloud

1. Push this repo to GitHub.
2. In Streamlit Community Cloud, create a new app from the repo.
3. Set entrypoint to `streamlit_app.py`.
4. Deployment should install from `requirements.txt`.
5. Keep cache files in the repo so cache-first mode works on cold start.
