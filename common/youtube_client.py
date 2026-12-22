"""Client YouTube Data API v3 partagé."""

from __future__ import annotations

from typing import Any


def create_youtube_client(api_key: str) -> Any:
    try:
        from googleapiclient.discovery import build
    except ImportError as exc:
        raise RuntimeError(
            "Le paquet 'google-api-python-client' n'est pas installé. Exécute : pip install -r requirements.txt"
        ) from exc
    return build("youtube", "v3", developerKey=api_key, cache_discovery=False)


def fetch_youtube_stats(
    youtube_client: Any,
    query: str,
    published_after_iso: str,
    *,
    max_results: int = 50,
    region_code: str | None = None,
    relevance_language: str | None = None,
) -> tuple[int, int, int]:
    """Retourne (new_videos_7d, views_7d, quota_units_used)."""
    search_kwargs: dict[str, Any] = {
        "q": query,
        "type": "video",
        "publishedAfter": published_after_iso,
        "part": "id",
        "maxResults": max_results,
        "order": "date",
    }
    if region_code:
        search_kwargs["regionCode"] = region_code
    if relevance_language:
        search_kwargs["relevanceLanguage"] = relevance_language

    search_resp = youtube_client.search().list(**search_kwargs).execute()
    quota_used = 100

    video_ids: list[str] = []
    seen: set[str] = set()
    for entry in search_resp.get("items", []):
        vid = (entry.get("id") or {}).get("videoId")
        if vid and vid not in seen:
            seen.add(vid)
            video_ids.append(vid)

    new_videos_7d = len(video_ids)
    total_views = 0

    if video_ids:
        for i in range(0, len(video_ids), 50):
            batch = video_ids[i : i + 50]
            stats_resp = (
                youtube_client.videos()
                .list(id=",".join(batch), part="statistics")
                .execute()
            )
            quota_used += 1
            for video in stats_resp.get("items", []):
                views_str = (video.get("statistics") or {}).get("viewCount")
                if views_str is not None:
                    try:
                        total_views += int(views_str)
                    except ValueError:
                        pass

    return new_videos_7d, total_views, quota_used
