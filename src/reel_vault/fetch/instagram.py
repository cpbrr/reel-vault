"""Walk the account's saved posts.

`SavedScan` holds the stop logic and knows nothing about Instagram, so it can
be tested with plain lists. `iter_saved` is the thin adapter.
"""

from __future__ import annotations

import random
import re
import time
from collections.abc import Callable, Iterable, Iterator
from datetime import datetime, timezone

from reel_vault.fetch.session import Browser
from reel_vault.models import SavedPost

KIND_BY_MEDIA_TYPE = {1: "image", 2: "video", 8: "carousel"}
HASHTAG = re.compile(r"#(\w{1,150})")  # same pattern instaloader used for caption hashtags


def to_saved_post(media: dict) -> SavedPost:
    """One `media` object from Instagram's v1 saved feed."""
    caption = (media.get("caption") or {}).get("text") or ""
    fallback = "video" if media.get("video_versions") else "image"
    return SavedPost(
        shortcode=media["code"],
        kind=KIND_BY_MEDIA_TYPE.get(media.get("media_type"), fallback),
        owner=(media.get("user") or {}).get("username", ""),
        posted_at=datetime.fromtimestamp(media["taken_at"], timezone.utc),
        caption=caption,
        hashtags=HASHTAG.findall(caption.lower()),
    )


def iter_saved(browser: Browser, pause: tuple[float, float] = (2, 5)) -> Iterator[SavedPost]:
    """Saved posts, newest save first."""
    params: dict = {}
    while True:
        page = browser.api("feed/saved/posts/", params)
        for item in page.get("items", []):
            yield to_saved_post(item["media"])
        if not page.get("more_available") or not page.get("next_max_id"):
            return
        params = {"max_id": page["next_max_id"]}
        time.sleep(random.uniform(*pause))  # pace page loads like someone scrolling


class SavedScan:
    """Iterate saved posts as (post, is_new), stopping early when caught up.

    stop_after_known: stop after this many already-known posts in a row (0 = never).
    limit: stop after this many posts in total (0 = no limit).
    After iteration, `reached_end` says whether the whole saved list was walked.
    """

    def __init__(
        self,
        posts: Iterable[SavedPost],
        is_known: Callable[[str], bool],
        *,
        stop_after_known: int = 0,
        limit: int = 0,
    ):
        self._posts = posts
        self._is_known = is_known
        self._stop_after_known = stop_after_known
        self._limit = limit
        self.reached_end = False
        self.stop_reason: str | None = None

    def __iter__(self) -> Iterator[tuple[SavedPost, bool]]:
        seen = 0
        known_streak = 0
        for post in self._posts:
            is_new = not self._is_known(post.shortcode)
            known_streak = 0 if is_new else known_streak + 1
            seen += 1
            yield post, is_new
            # Checked after yielding so we never request a page we won't use.
            if self._stop_after_known and known_streak >= self._stop_after_known:
                self.stop_reason = "caught up"
                return
            if self._limit and seen >= self._limit:
                self.stop_reason = "limit"
                return
        self.reached_end = True
