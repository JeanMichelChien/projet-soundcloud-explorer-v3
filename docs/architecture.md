# Architecture Diagram

```mermaid
flowchart TD
    U[User]
    S[streamlit_app.py]
    C[app_core.py]
    T[graph_ui_template.py]
    A[(liked_artists.json)]
    B[(seed_artist_likes_cache.json)]
    D[(artists_to_discover.txt)]
    H[(liked_artist_graph.html)]
    SC[SoundCloud Web/API]

    U --> S
    S --> C
    C --> A
    C --> B
    C --> D
    C --> T
    C --> H
    C -. scrape mode .-> SC
    S --> H
```
