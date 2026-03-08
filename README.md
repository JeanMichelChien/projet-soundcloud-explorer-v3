# SoundCloud Liked Artists Explorer

Notebook project to discover artists from a SoundCloud account's like graph.

The workflow starts from one profile, gathers its liked artists (seed artists), then expands to the artists liked by those seeds (second degree). From that second degree, it highlights **artists to discover**: artists liked by seed artists but not directly liked by the original account.

## Setup

```bash
cd "projet soundcloud explorer v3"
source .venv/bin/activate
python -m pip install -U requests networkx pyvis ipywidgets
```

Open and run `soundcloud_liked_artists.ipynb` in order.

## Notebook GUI Controls

Near the top of the notebook, there is an optional control panel (ipywidgets) with:

- profile, default cache profile, data mode (`auto` / `cache` / `scrape`)
- quick-test toggle and scraping limits
- graph scope (`focused` / `all`) and heavy-render thresholds

Press **Apply settings** to update `NOTEBOOK_CONFIG`, then run the notebook cells normally.

## Data Source Modes

In the notebook config cell:

- `profile`
- `default_cache_profile`
- `data_mode`

Supported values for `data_mode`:

- `"auto"`: uses cache for the default profile, scraping for any other profile.
- `"cache"`: cache-only mode (no network calls).
- `"scrape"`: live scraping mode.

Cache files used:

- `liked_artists.json` for first-degree artists.
- `seed_artist_likes_cache.json` for second-degree seed likes.

## Notebook Flow

1. Resolve profile and load first-degree liked artists (`artists`).
2. Build second-degree edges from seed artists (`edges`).
3. Compute `artists_to_discover_ranked` (not already liked by the original account).
4. Build and export interactive graph to HTML.

## Graph Scope Controls

Graph controls are in the graph filtering/export cells:

- `graph_scope_mode = "focused"` or `"all"`
- `all_mode_confirm_heavy = False`
- `heavy_node_threshold = 12000`
- `heavy_edge_threshold = 50000`

Behavior:

- `focused` (default): sampled/capped graph for readability and browser performance.
- `all`: includes all nodes (seed + known + artists to discover).

Safety guard:

- If `graph_scope_mode == "all"` and counts exceed thresholds, HTML generation is blocked unless `all_mode_confirm_heavy = True`.

## Output Files

- `liked_artists.json`: first-degree liked artists.
- `seed_artist_likes_cache.json`: cached second-degree likes for seed artists.
- `artists_to_discover.txt`: text export of suggested artists.
- `liked_artist_graph.html`: interactive graph.

## Performance Guidance

- Use `focused` mode for everyday exploration.
- Use `all` mode only when you explicitly need full coverage and can tolerate heavy rendering.
- For large profiles, keep `quick_test = True` while iterating settings.

## Sharing On GitHub (Secrets + Privacy)

- No API key or token is required in this project.
- The SoundCloud `client_id` is resolved dynamically at runtime and is not stored as a secret in the repo.
- A `.gitignore` is included to avoid committing local/generated exports (`liked_artists.json`, cache files, graph HTML, etc.).
- If you already tracked those files in git, untrack them before sharing:

```bash
git rm --cached liked_artists.json seed_artist_likes_cache.json artists_to_discover.txt liked_artist_graph.html
```

- Before publishing the notebook, clear outputs if you do not want to share personal listening-derived results:

```bash
jupyter nbconvert --ClearOutputPreprocessor.enabled=True --inplace soundcloud_liked_artists.ipynb
```
