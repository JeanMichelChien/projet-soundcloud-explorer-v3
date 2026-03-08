from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
import json
import re
import time
from typing import Any, Literal
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

import networkx as nx
from networkx.algorithms.community import greedy_modularity_communities
from pyvis.network import Network
import requests

from graph_ui_template import build_graph_overlay

DataMode = Literal["auto", "cache", "scrape"]
GraphScopeMode = Literal["focused", "all"]
Artist = dict[str, Any]
Edge = tuple[Artist, Artist]


@dataclass(slots=True)
class AppConfig:
    profile: str = "luigi28000"
    default_cache_profile: str = "luigi28000"
    data_mode: DataMode = "auto"
    graph_scope_mode: GraphScopeMode = "focused"
    max_seed_artists: int = 20
    max_discover: int = 350
    max_known: int = 300
    quick_test: bool = False
    first_degree_likes_limit: int | None = None
    likes_per_artist: int | None = None
    sleep_sec: float | None = None
    allow_scrape: bool = False
    all_mode_confirm_heavy: bool = False
    heavy_node_threshold: int = 12000
    heavy_edge_threshold: int = 50000
    min_degree_artists_to_discover: int = 1
    min_degree_known: int = 1
    include_all_seeds: bool = True
    label_top_artists_to_discover: int = 20
    focused_seed_nodes: int = 20
    focus_top_communities: int = 2
    label_density_default: int = 25
    zoom_label_threshold: float = 1.6
    show_only_artists_to_discover: bool = False
    liked_artists_cache_path: Path = field(default_factory=lambda: Path("liked_artists.json"))
    seed_likes_cache_path: Path = field(default_factory=lambda: Path("seed_artist_likes_cache.json"))
    seed_likes_quick_cache_path: Path = field(default_factory=lambda: Path("seed_artist_likes_cache.quicktest.json"))
    artists_to_discover_output_path: Path = field(default_factory=lambda: Path("artists_to_discover.txt"))
    graph_output_path: Path = field(default_factory=lambda: Path("liked_artist_graph.html"))


@dataclass(slots=True)
class AnalysisResult:
    config: AppConfig
    effective_mode: Literal["cache", "scrape"]
    artists: list[Artist]
    seed_artists: list[Artist]
    edges: list[Edge]
    artists_to_discover_ranked: list[dict[str, Any]]
    known_ranked: list[dict[str, Any]]
    original_artist_ids: set[int]
    artists_to_discover_ids: set[int]
    full_graph: nx.Graph
    render_graph: nx.Graph
    cluster_summary: list[dict[str, Any]]
    kept_artists_to_discover: list[int]
    kept_known: list[int]
    kept_seeds: list[int]
    graph_rendered_nodes: int
    graph_rendered_edges: int
    graph_sampling_note: str
    graph_heavy_guard_triggered: bool
    graph_heavy_guard_message: str | None
    summary: dict[str, Any]
    discover_text: str
    cache_path_used: Path

    @property
    def metrics(self) -> dict[str, int]:
        known_count = sum(
            1
            for _, data in self.render_graph.nodes(data=True)
            if data.get("kind") == "liked" and data.get("known", True)
        )
        discover_count = sum(
            1
            for _, data in self.render_graph.nodes(data=True)
            if data.get("kind") == "liked" and not data.get("known", True)
        )
        seed_count = sum(1 for _, data in self.render_graph.nodes(data=True) if data.get("kind") == "seed")
        return {
            "seed": seed_count,
            "known": known_count,
            "discover": discover_count,
            "nodes": self.graph_rendered_nodes,
            "edges": self.graph_rendered_edges,
        }


def make_session() -> requests.Session:
    session = requests.Session()
    session.headers.update(
        {
            "User-Agent": (
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/122.0.0.0 Safari/537.36"
            ),
            "Accept": "text/html,application/json;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        }
    )
    return session


def extract_hydration(html: str) -> list[dict[str, Any]]:
    match = re.search(r"window\.__sc_hydration\s*=\s*(\[.*?\])\s*;", html, re.S)
    if not match:
        return []
    try:
        parsed = json.loads(match.group(1))
        return parsed if isinstance(parsed, list) else []
    except json.JSONDecodeError:
        return []


def extract_user_from_hydration(hydration: list[dict[str, Any]]) -> tuple[int | None, str | None, str | None]:
    for item in hydration:
        if item.get("hydratable") == "user":
            data = item.get("data", {})
            return data.get("id"), data.get("permalink"), data.get("username")
    return None, None, None


def get_client_id(session: requests.Session) -> str:
    home = session.get("https://soundcloud.com/", timeout=20).text
    script_urls = re.findall(
        r"<script[^>]+src=\"(https?://a-v2\.sndcdn\.com/assets/[^\"]+\.js)\"",
        home,
    )
    if not script_urls:
        script_urls = re.findall(r"<script[^>]+src=\"//a-v2\.sndcdn\.com/assets/[^\"]+\.js\"", home)
        script_urls = ["https:" + url for url in script_urls]

    patterns = [
        r"client_id:\"([a-zA-Z0-9]{20,})\"",
        r"client_id=([a-zA-Z0-9]{20,})",
    ]
    for url in script_urls:
        js = session.get(url, timeout=20).text
        for pat in patterns:
            match = re.search(pat, js)
            if match:
                return match.group(1)
    raise RuntimeError("client_id not found in SoundCloud assets")


def resolve_user_id(permalink: str, client_id: str, session: requests.Session) -> tuple[int | None, dict[str, Any] | None, Any]:
    url = "https://api-v2.soundcloud.com/resolve"
    params = {"url": f"https://soundcloud.com/{permalink}", "client_id": client_id}
    resp = session.get(url, params=params, timeout=20)
    if resp.status_code != 200:
        return None, None, resp
    data = resp.json()
    return data.get("id"), data, resp


def resolve_user_id_from_html(permalink: str, session: requests.Session) -> tuple[int | None, dict[str, Any] | None, Any]:
    url = f"https://soundcloud.com/{permalink}/likes"
    resp = session.get(url, timeout=20)
    if resp.status_code != 200:
        return None, None, resp
    hydration = extract_hydration(resp.text)
    user_id, user_permalink, username = extract_user_from_hydration(hydration)
    return user_id, {"permalink": user_permalink, "username": username}, resp


def fetch_likes(user_id: int, client_id: str, session: requests.Session, limit: int = 200) -> list[dict[str, Any]]:
    url = f"https://api-v2.soundcloud.com/users/{user_id}/likes"
    params = {"client_id": client_id, "limit": limit, "offset": 0, "linked_partitioning": 1}
    results: list[dict[str, Any]] = []

    while True:
        resp = session.get(url, params=params, timeout=20)
        resp.raise_for_status()
        data = resp.json()
        results.extend(data.get("collection", []))
        next_href = data.get("next_href")
        if not next_href:
            break

        parsed = urlparse(next_href)
        q = parse_qs(parsed.query)
        q["client_id"] = [client_id]
        if "limit" not in q:
            q["limit"] = [str(limit)]
        query = urlencode({k: v for k, v in q.items()}, doseq=True)
        url = urlunparse(parsed._replace(query=query))
        params = None
        time.sleep(0.2)

    return results


def extract_artists_from_likes(likes: list[dict[str, Any]]) -> list[Artist]:
    artists: dict[int, Artist] = {}
    for entry in likes:
        track = entry.get("track") or entry.get("playlist") or entry
        if not isinstance(track, dict):
            continue
        user = track.get("user")
        if not isinstance(user, dict):
            continue
        user_id = user.get("id")
        if user_id is None:
            continue
        artists[user_id] = {
            "id": user_id,
            "username": user.get("username"),
            "permalink": user.get("permalink"),
            "permalink_url": user.get("permalink_url"),
        }
    return list(artists.values())


def load_cache(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
        return parsed if isinstance(parsed, dict) else {}
    except json.JSONDecodeError:
        return {}


def save_cache(path: Path, cache: dict[str, Any]) -> None:
    path.write_text(json.dumps(cache, indent=2), encoding="utf-8")


def fetch_seed_artist_likes(
    seed_artists: list[Artist],
    client_id: str | None,
    session: requests.Session | None,
    likes_per_artist: int = 50,
    sleep_sec: float = 0.25,
    use_cache: bool = True,
    cache_path: Path = Path("seed_artist_likes_cache.json"),
    cache_only: bool = False,
) -> list[Edge]:
    cache = load_cache(cache_path) if (use_cache or cache_only) else {}
    all_edges: list[Edge] = []

    for seed in seed_artists:
        seed_id = seed.get("id")
        if seed_id is None:
            continue

        seed_key = str(seed_id)
        if (use_cache or cache_only) and seed_key in cache:
            liked_artists = cache[seed_key]
        elif cache_only:
            continue
        else:
            if client_id is None or session is None:
                raise ValueError("Scraping mode requires both client_id and session")
            likes = fetch_likes(seed_id, client_id, session, limit=likes_per_artist)
            liked_artists = extract_artists_from_likes(likes)
            if use_cache:
                cache[seed_key] = liked_artists
                save_cache(cache_path, cache)

        for liked in liked_artists:
            all_edges.append((seed, liked))

        if not cache_only and sleep_sec:
            time.sleep(sleep_sec)
    return all_edges


def determine_effective_mode(config: AppConfig) -> Literal["cache", "scrape"]:
    valid_modes: set[str] = {"auto", "cache", "scrape"}
    if config.data_mode not in valid_modes:
        raise ValueError(f"data_mode must be one of {sorted(valid_modes)}")
    if config.data_mode == "cache":
        return "cache"
    if config.data_mode == "scrape":
        return "scrape"
    return "cache" if config.profile == config.default_cache_profile else "scrape"


def estimate_scrape_requests(config: AppConfig) -> int:
    seed_calls = max(config.max_seed_artists, 0)
    # Resolve flow + first degree + one request per seed artist.
    return 3 + seed_calls


def _sanitize_positive(value: int | None, fallback: int) -> int:
    if value is None:
        return fallback
    return value if value > 0 else fallback


def _build_ranked_lists(seed_artists: list[Artist], artists: list[Artist], edges: list[Edge]) -> tuple[list[dict[str, Any]], list[dict[str, Any]], set[int], set[int]]:
    original_artist_ids = {a.get("id") for a in artists if a.get("id") is not None}
    seed_name_map = {
        a.get("id"): (a.get("username") or a.get("permalink") or str(a.get("id")))
        for a in seed_artists
        if a.get("id") is not None
    }

    second_degree_ids = {liked.get("id") for _, liked in edges if liked.get("id") is not None}
    artists_to_discover_ids = second_degree_ids - original_artist_ids

    discover_by_artist: dict[int, set[int]] = defaultdict(set)
    discover_meta: dict[int, Artist] = {}
    known_by_artist: dict[int, set[int]] = defaultdict(set)
    known_meta: dict[int, Artist] = {}

    for seed, liked in edges:
        sid = seed.get("id")
        lid = liked.get("id")
        if sid is None or lid is None:
            continue
        if lid in artists_to_discover_ids:
            discover_by_artist[lid].add(sid)
            if lid not in discover_meta:
                discover_meta[lid] = liked
        elif lid in original_artist_ids:
            known_by_artist[lid].add(sid)
            if lid not in known_meta:
                known_meta[lid] = liked

    artists_to_discover_ranked = sorted(
        [
            {
                "id": lid,
                "username": (discover_meta[lid].get("username") or discover_meta[lid].get("permalink") or str(lid)),
                "permalink_url": discover_meta[lid].get("permalink_url"),
                "seed_count": len(seeds),
                "seed_names": [seed_name_map[s] for s in sorted(seeds) if s in seed_name_map],
            }
            for lid, seeds in discover_by_artist.items()
        ],
        key=lambda x: (x["seed_count"], x["username"].lower()),
        reverse=True,
    )

    known_ranked = sorted(
        [
            {
                "id": lid,
                "username": (known_meta[lid].get("username") or known_meta[lid].get("permalink") or str(lid)),
                "permalink_url": known_meta[lid].get("permalink_url"),
                "seed_count": len(seeds),
                "seed_names": [seed_name_map[s] for s in sorted(seeds) if s in seed_name_map],
            }
            for lid, seeds in known_by_artist.items()
        ],
        key=lambda x: (x["seed_count"], x["username"].lower()),
        reverse=True,
    )
    return artists_to_discover_ranked, known_ranked, original_artist_ids, artists_to_discover_ids


def _build_graph(seed_artists: list[Artist], edges: list[Edge], original_artist_ids: set[int], artists_to_discover_ids: set[int]) -> nx.Graph:
    graph = nx.Graph()
    for seed in seed_artists:
        seed_id = seed.get("id")
        if seed_id is None:
            continue
        label = seed.get("username") or seed.get("permalink") or str(seed_id)
        graph.add_node(seed_id, label=label, kind="seed", known=True, permalink_url=seed.get("permalink_url"))

    for seed, liked in edges:
        seed_id = seed.get("id")
        liked_id = liked.get("id")
        if seed_id is None or liked_id is None:
            continue
        if graph.has_node(liked_id) and graph.nodes[liked_id].get("kind") == "seed":
            continue

        known = liked_id in original_artist_ids
        if not graph.has_node(liked_id):
            label = liked.get("username") or liked.get("permalink") or str(liked_id)
            graph.add_node(liked_id, label=label, kind="liked", known=known, permalink_url=liked.get("permalink_url"))
        graph.add_edge(seed_id, liked_id)
    return graph


def _filter_graph_for_scope(
    graph: nx.Graph,
    config: AppConfig,
    artists_to_discover_ids: set[int],
) -> tuple[nx.Graph, list[int], list[int], list[int], str, bool, str | None, dict[str, Any]]:
    valid_scope_modes: set[str] = {"focused", "all"}
    if config.graph_scope_mode not in valid_scope_modes:
        raise ValueError(f"graph_scope_mode must be one of {sorted(valid_scope_modes)}")

    liked_degrees = {n: degree for n, degree in graph.degree() if graph.nodes[n].get("kind") == "liked"}
    seed_support_counts = {
        n: sum(1 for m in graph.neighbors(n) if graph.nodes[m].get("kind") == "seed")
        for n, data in graph.nodes(data=True)
        if data.get("kind") == "liked"
    }

    def sort_by_priority(nodes: list[int]) -> list[int]:
        return sorted(
            nodes,
            key=lambda n: (seed_support_counts.get(n, 0), liked_degrees.get(n, 0)),
            reverse=True,
        )

    if artists_to_discover_ids:
        artists_to_discover_liked = [
            n for n, data in graph.nodes(data=True) if data.get("kind") == "liked" and n in artists_to_discover_ids
        ]
    else:
        artists_to_discover_liked = [
            n for n, data in graph.nodes(data=True) if data.get("kind") == "liked" and not data.get("known", True)
        ]
    known_liked = [n for n, data in graph.nodes(data=True) if data.get("kind") == "liked" and data.get("known", True)]

    if config.graph_scope_mode == "all":
        render_graph = graph.copy()
        kept_artists_to_discover = artists_to_discover_liked
        kept_known = known_liked
        kept_seeds = [n for n, data in graph.nodes(data=True) if data.get("kind") == "seed"]
        graph_sampling_note = "All-mode: rendering the full second-degree graph (no node caps)."
    else:
        discover_ranked_nodes = [
            n
            for n in sort_by_priority(artists_to_discover_liked)
            if liked_degrees.get(n, 0) >= config.min_degree_artists_to_discover
        ]
        discover_multi_seed = [n for n in discover_ranked_nodes if seed_support_counts.get(n, 0) >= 2]
        discover_single_seed = [n for n in discover_ranked_nodes if seed_support_counts.get(n, 0) < 2]
        kept_artists_to_discover = (discover_multi_seed + discover_single_seed)[: config.max_discover]

        known_ranked_nodes = [n for n in sort_by_priority(known_liked) if liked_degrees.get(n, 0) >= config.min_degree_known]
        known_multi_seed = [n for n in known_ranked_nodes if seed_support_counts.get(n, 0) >= 2]
        known_single_seed = [n for n in known_ranked_nodes if seed_support_counts.get(n, 0) < 2]
        kept_known = (known_multi_seed + known_single_seed)[: config.max_known]

        seen: set[int] = set()
        kept_liked: list[int] = []
        for node_id in kept_artists_to_discover + kept_known:
            if node_id in seen:
                continue
            seen.add(node_id)
            kept_liked.append(node_id)

        kept_liked_set = set(kept_liked)
        kept_seeds = []
        for node_id, data in graph.nodes(data=True):
            if data.get("kind") != "seed":
                continue
            if config.include_all_seeds or any(graph.has_edge(node_id, liked) for liked in kept_liked_set):
                kept_seeds.append(node_id)

        if config.focused_seed_nodes and config.focused_seed_nodes > 0:
            kept_seeds = sorted(kept_seeds, key=lambda n: graph.degree(n), reverse=True)[: config.focused_seed_nodes]

        sub_nodes = kept_seeds + kept_liked
        render_graph = graph.subgraph(sub_nodes).copy()
        graph_sampling_note = "Focused mode: this graph is intentionally sampled/capped."

    # Keep only seeds connected to >=2 non-seed nodes.
    seed_nodes_without_non_seed = [
        n
        for n, data in render_graph.nodes(data=True)
        if data.get("kind") == "seed"
        and sum(1 for m in render_graph.neighbors(n) if render_graph.nodes[m].get("kind") != "seed") < 2
    ]
    if seed_nodes_without_non_seed:
        render_graph.remove_nodes_from(seed_nodes_without_non_seed)

    kept_seeds = [n for n, data in render_graph.nodes(data=True) if data.get("kind") == "seed"]
    kept_artists_to_discover = [
        n
        for n, data in render_graph.nodes(data=True)
        if data.get("kind") == "liked" and not data.get("known", True)
    ]
    kept_known = [
        n
        for n, data in render_graph.nodes(data=True)
        if data.get("kind") == "liked" and data.get("known", True)
    ]

    graph_rendered_nodes = render_graph.number_of_nodes()
    graph_rendered_edges = render_graph.number_of_edges()
    graph_heavy_guard_triggered = (
        config.graph_scope_mode == "all"
        and (graph_rendered_nodes > config.heavy_node_threshold or graph_rendered_edges > config.heavy_edge_threshold)
        and not config.all_mode_confirm_heavy
    )

    graph_heavy_guard_message = None
    if graph_heavy_guard_triggered:
        graph_heavy_guard_message = (
            f"All-mode is heavy ({graph_rendered_nodes:,} nodes, {graph_rendered_edges:,} edges). "
            "Set all_mode_confirm_heavy=True to generate HTML anyway, "
            "or switch graph_scope_mode='focused'."
        )

    summary = {
        "graph_scope_mode": config.graph_scope_mode,
        "all_mode_confirm_heavy": config.all_mode_confirm_heavy,
        "artists_to_discover_total": len(artists_to_discover_liked),
        "known_total": len(known_liked),
        "kept_artists_to_discover": len(kept_artists_to_discover),
        "kept_known": len(kept_known),
        "kept_seeds": len(kept_seeds),
        "nodes": graph_rendered_nodes,
        "edges": graph_rendered_edges,
        "heavy_guard_triggered": graph_heavy_guard_triggered,
        "sampling_note": graph_sampling_note,
    }
    return (
        render_graph,
        kept_artists_to_discover,
        kept_known,
        kept_seeds,
        graph_sampling_note,
        graph_heavy_guard_triggered,
        graph_heavy_guard_message,
        summary,
    )


def _add_communities(render_graph: nx.Graph, scope_mode: GraphScopeMode) -> list[dict[str, Any]]:
    run_community_detection = scope_mode != "all"
    cluster_summary: list[dict[str, Any]] = []

    if run_community_detection:
        communities = list(greedy_modularity_communities(render_graph)) if render_graph.number_of_nodes() else []
        community_map: dict[int, int] = {}
        for idx, comm in enumerate(communities):
            for node_id in comm:
                community_map[node_id] = idx
        for node_id, comm in community_map.items():
            render_graph.nodes[node_id]["community"] = comm

        for idx, comm in enumerate(communities):
            nodes = list(comm)
            seeds = [n for n in nodes if render_graph.nodes[n].get("kind") == "seed"]
            artists_to_discover = [
                n
                for n in nodes
                if render_graph.nodes[n].get("kind") == "liked" and not render_graph.nodes[n].get("known", True)
            ]
            top_artists_to_discover = sorted(artists_to_discover, key=lambda n: render_graph.degree(n), reverse=True)[:10]
            cluster_summary.append(
                {
                    "community": idx,
                    "size": len(nodes),
                    "seed_count": len(seeds),
                    "artists_to_discover_count": len(artists_to_discover),
                    "top_artists_to_discover": [render_graph.nodes[n].get("label", str(n)) for n in top_artists_to_discover],
                }
            )
    else:
        for node_id in render_graph.nodes():
            render_graph.nodes[node_id]["community"] = None
    return cluster_summary


def run_analysis(config: AppConfig) -> AnalysisResult:
    effective_mode = determine_effective_mode(config)
    if effective_mode == "scrape" and not config.allow_scrape:
        raise PermissionError(
            "Scrape mode requires allow_scrape=True. Enable the confirmation toggle in the Streamlit sidebar."
        )

    first_degree_default = 40 if config.quick_test else 200
    first_degree_likes_limit = _sanitize_positive(config.first_degree_likes_limit, first_degree_default)

    session: requests.Session | None = None
    client_id: str | None = None

    if effective_mode == "cache":
        if not config.liked_artists_cache_path.exists():
            raise FileNotFoundError(
                f"Cache-only mode requires {config.liked_artists_cache_path} to exist. "
                "Switch to scrape mode to refresh data."
            )
        artists_raw = json.loads(config.liked_artists_cache_path.read_text(encoding="utf-8"))
        if not isinstance(artists_raw, list):
            raise ValueError(f"Expected a list in {config.liked_artists_cache_path}")
        artists: list[Artist] = artists_raw
    else:
        session = make_session()
        client_id = get_client_id(session)

        user_id, user_data, resolve_resp = resolve_user_id(config.profile, client_id, session)
        if user_id is None:
            user_id, user_data, html_resp = resolve_user_id_from_html(config.profile, session)
            if user_id is None:
                raise RuntimeError(
                    f"Could not resolve user id for {config.profile}. "
                    f"resolve_status={getattr(resolve_resp, 'status_code', None)}, "
                    f"html_status={getattr(html_resp, 'status_code', None)}"
                )
        likes = fetch_likes(user_id, client_id, session, limit=first_degree_likes_limit)
        artists = extract_artists_from_likes(likes)
        config.liked_artists_cache_path.write_text(json.dumps(artists, indent=2), encoding="utf-8")

    likes_per_artist_default = 12 if config.quick_test else 50
    likes_per_artist = _sanitize_positive(config.likes_per_artist, likes_per_artist_default)
    sleep_sec = config.sleep_sec if config.sleep_sec is not None else (0.6 if config.quick_test else 1.0)
    if sleep_sec < 0:
        sleep_sec = 0.0

    max_seed_artists = max(config.max_seed_artists, 0)
    seed_artists = artists[:max_seed_artists] if max_seed_artists else artists

    cache_path = config.seed_likes_cache_path
    if config.quick_test and config.seed_likes_quick_cache_path.exists():
        cache_path = config.seed_likes_quick_cache_path

    edges = fetch_seed_artist_likes(
        seed_artists=seed_artists,
        client_id=client_id,
        session=session,
        likes_per_artist=likes_per_artist,
        sleep_sec=sleep_sec,
        use_cache=True,
        cache_path=cache_path,
        cache_only=(effective_mode == "cache"),
    )

    (
        artists_to_discover_ranked,
        known_ranked,
        original_artist_ids,
        artists_to_discover_ids,
    ) = _build_ranked_lists(seed_artists=seed_artists, artists=artists, edges=edges)

    discover_names = [item["username"] for item in artists_to_discover_ranked]
    discover_text = "\n".join(discover_names)
    config.artists_to_discover_output_path.write_text(discover_text, encoding="utf-8")

    graph = _build_graph(
        seed_artists=seed_artists,
        edges=edges,
        original_artist_ids=original_artist_ids,
        artists_to_discover_ids=artists_to_discover_ids,
    )

    (
        render_graph,
        kept_artists_to_discover,
        kept_known,
        kept_seeds,
        graph_sampling_note,
        graph_heavy_guard_triggered,
        graph_heavy_guard_message,
        summary,
    ) = _filter_graph_for_scope(
        graph=graph,
        config=config,
        artists_to_discover_ids=artists_to_discover_ids,
    )
    cluster_summary = _add_communities(render_graph=render_graph, scope_mode=config.graph_scope_mode)

    return AnalysisResult(
        config=config,
        effective_mode=effective_mode,
        artists=artists,
        seed_artists=seed_artists,
        edges=edges,
        artists_to_discover_ranked=artists_to_discover_ranked,
        known_ranked=known_ranked,
        original_artist_ids={int(i) for i in original_artist_ids if i is not None},
        artists_to_discover_ids={int(i) for i in artists_to_discover_ids if i is not None},
        full_graph=graph,
        render_graph=render_graph,
        cluster_summary=cluster_summary,
        kept_artists_to_discover=kept_artists_to_discover,
        kept_known=kept_known,
        kept_seeds=kept_seeds,
        graph_rendered_nodes=render_graph.number_of_nodes(),
        graph_rendered_edges=render_graph.number_of_edges(),
        graph_sampling_note=graph_sampling_note,
        graph_heavy_guard_triggered=graph_heavy_guard_triggered,
        graph_heavy_guard_message=graph_heavy_guard_message,
        summary=summary,
        discover_text=discover_text,
        cache_path_used=cache_path,
    )


def render_graph_html(result: AnalysisResult, config: AppConfig | None = None) -> str:
    config = config or result.config
    if result.graph_heavy_guard_triggered:
        raise RuntimeError(result.graph_heavy_guard_message or "Heavy graph guard triggered.")

    render_graph = result.render_graph
    net = Network(
        height="750px",
        width="100%",
        bgcolor="#0b0f14",
        font_color="#e6e6e6",
        notebook=False,
        cdn_resources="remote",
    )
    net.force_atlas_2based(
        gravity=-30,
        central_gravity=0.02,
        spring_length=110,
        spring_strength=0.08,
        damping=0.7,
    )

    show_top_communities_only = False if config.graph_scope_mode == "all" else True

    def node_size(node_id: int) -> float:
        degree = render_graph.degree(node_id)
        if render_graph.nodes[node_id].get("kind") == "seed":
            return min(44, 14 + degree * 1.3)
        return min(24, 5 + degree * 0.9)

    top_artists_to_discover_ids = [u["id"] for u in result.artists_to_discover_ranked[: config.label_top_artists_to_discover]]
    seed_ids = [n for n, data in render_graph.nodes(data=True) if data.get("kind") == "seed"]
    always_label_ids = set(seed_ids + top_artists_to_discover_ids)
    always_label_ids_json = json.dumps(list(always_label_ids))

    focus_communities: set[int] = set()
    if result.cluster_summary:
        sorted_comms = sorted(
            result.cluster_summary,
            key=lambda x: x.get("artists_to_discover_count", 0),
            reverse=True,
        )
        focus_communities = {comm["community"] for comm in sorted_comms[: config.focus_top_communities]}

    focused_liked_nodes: set[int] = set()
    if show_top_communities_only and focus_communities:
        focused_liked_nodes = {
            n
            for n, data in render_graph.nodes(data=True)
            if data.get("kind") == "liked" and data.get("community") in focus_communities
        }

    seed_count = 0
    artists_to_discover_count = 0
    known_count = 0
    account_label = config.profile

    for node_id, data in render_graph.nodes(data=True):
        kind = data.get("kind")
        known = data.get("known", True)
        if kind == "seed":
            category = "seed"
            seed_count += 1
        else:
            category = "artists_to_discover" if not known else "known"
            if category == "artists_to_discover":
                artists_to_discover_count += 1
            else:
                known_count += 1

        if config.show_only_artists_to_discover and (kind == "liked") and known:
            continue

        label = data.get("label", str(node_id))
        community = data.get("community", None)
        degree = render_graph.degree(node_id)
        permalink_url = data.get("permalink_url")

        if kind == "seed":
            color = "#f39c12"
        else:
            color = "#2ecc71" if not known else "#5dade2"

        category_label = {
            "seed": f"Artists liked by {account_label}",
            "known": "Known artists",
            "artists_to_discover": "Artists to discover",
        }.get(category, category)

        link_html = f"<br><a href='{permalink_url}' target='_blank'>Open on SoundCloud</a>" if permalink_url else ""
        title = (
            f"<strong>{label}</strong>"
            f"<br>Category: {category_label}"
            f"<br>Degree: {degree}"
            f"<br>Community: {community}"
            f"<br>Known to {account_label}: {known}"
            f"{link_html}"
        )

        if show_top_communities_only and focus_communities:
            if kind == "seed":
                visible_non_seed_neighbors = sum(1 for neighbor in render_graph.neighbors(node_id) if neighbor in focused_liked_nodes)
                focus = visible_non_seed_neighbors >= 2
            else:
                focus = community in focus_communities
        else:
            focus = True

        show_label = (kind == "seed") or (node_id in always_label_ids)
        default_label = label if show_label else ""

        net.add_node(
            node_id,
            label=default_label,
            title=title,
            color=color,
            size=node_size(node_id),
            category=category,
            full_label=label,
            default_label=default_label,
            degree=degree,
            focus=bool(focus),
        )

    for source, target in render_graph.edges():
        if config.show_only_artists_to_discover:
            if render_graph.nodes.get(source, {}).get("known", True) or render_graph.nodes.get(target, {}).get("known", True):
                continue
        net.add_edge(source, target, color="#2c3e50")

    graph_scope_label = "all" if config.graph_scope_mode == "all" else "focused"
    graph_counts_line = f"Scope: {graph_scope_label} | Rendered: {result.graph_rendered_nodes:,} nodes / {result.graph_rendered_edges:,} edges"
    graph_note_line = (
        result.graph_sampling_note
        if config.graph_scope_mode == "focused"
        else "All-mode includes all seed, known, and artists-to-discover nodes."
    )
    overlay_html = build_graph_overlay(
        account_label=account_label,
        graph_counts_line=graph_counts_line,
        graph_note_line=graph_note_line,
        seed_count=seed_count,
        known_count=known_count,
        artists_to_discover_count=artists_to_discover_count,
        label_density_default=config.label_density_default,
        focus_checked_attr="checked" if show_top_communities_only else "",
        zoom_label_threshold=config.zoom_label_threshold,
        always_label_ids_json=always_label_ids_json,
    )

    html = net.generate_html()
    return html.replace("</body>", overlay_html + "</body>")


def save_graph_html(html: str, path: Path) -> Path:
    path.write_text(html, encoding="utf-8")
    return path
