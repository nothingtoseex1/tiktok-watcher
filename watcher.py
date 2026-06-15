"""TikTok Lives watcher — runs on GitHub Actions cron every 5 minutes.

For each unique handle in public.tiktok_idols (Supabase), checks whether
the creator is live and updates is_live + last_checked_at on every row
referencing that handle. Sets went_live_at on offline->live transitions.
Best-effort backfill of display_name from the TikTok profile page.

The database is the only state: nothing persists between runs.
"""
import asyncio
import logging
import os
import random
import re
from datetime import datetime, timezone

import httpx
from supabase import Client, create_client
from TikTokLive import TikTokLiveClient

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
)
log = logging.getLogger("watcher")

SUPABASE_URL = os.environ["SUPABASE_URL"]
SUPABASE_SERVICE_ROLE_KEY = os.environ["SUPABASE_SERVICE_ROLE_KEY"]

# A real-browser UA reduces the chance of TikTok serving us a bot wall on
# the og:title fetch. The TikTokLive library handles its own UAs.
UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)


class RateLimited(Exception):
    """TikTok returned 429. The caller should stop the run early — the
    next cron tick (≤5 min away) will get a fresh GitHub Actions runner
    IP, which is usually enough for TikTok to relax."""


async def fetch_display_name(handle: str, http: httpx.AsyncClient) -> str | None:
    """Best-effort scrape of the TikTok profile page's og:title meta tag.
    The tag looks like: '<DisplayName> (@<handle>) | TikTok'. Returns None
    on most failures — a missing display name should never break the run.
    A 429 is the exception: it propagates as RateLimited so the caller can
    abort the rest of the loop instead of compounding the problem."""
    try:
        r = await http.get(f"https://www.tiktok.com/@{handle.lstrip('@')}")
        if r.status_code == 429:
            raise RateLimited(f"429 from tiktok.com/@{handle}")
        if r.status_code != 200:
            log.warning(
                "display_name fetch %s: non-200 status=%s",
                handle, r.status_code,
            )
            return None
        m = re.search(
            r'<meta property="og:title" content="([^|"]+?)\s*\(@', r.text
        )
        return m.group(1).strip() if m else None
    except RateLimited:
        raise
    except Exception as e:  # noqa: BLE001 — defensive: never abort the run
        log.debug("display_name fetch failed for %s: %s", handle, e)
        return None


async def fetch_is_live(handle: str) -> bool:
    unique_id = handle if handle.startswith("@") else f"@{handle}"
    client = TikTokLiveClient(unique_id=unique_id)
    return await client.is_live()


async def main() -> None:
    sb: Client = create_client(SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY)
    # Per-idol watcher kill-switch — disabled rows are excluded entirely
    # so we don't update their is_live / last_checked_at. Mirrors the gate
    # in hobbydb's tiktok-watch edge function.
    rows = (
        sb.table("tiktok_idols")
        .select("handle, is_live, display_name")
        .eq("watcher_enabled", True)
        .execute()
        .data
    )
    if not rows:
        log.info("no idols to check")
        return

    # Dedup by handle: if 50 users follow the same idol, we still only hit
    # TikTok once per cron run.
    by_handle: dict[str, list[dict]] = {}
    for row in rows:
        by_handle.setdefault(row["handle"], []).append(row)

    log.info(
        "checking %d unique handles across %d rows",
        len(by_handle), len(rows),
    )
    now = datetime.now(timezone.utc).isoformat()

    # Randomize order each run so TikTok can't pattern-match a fixed
    # sequence as "the watcher". Insertion order is otherwise predictable
    # because dicts preserve it.
    handles = list(by_handle.items())
    random.shuffle(handles)

    async with httpx.AsyncClient(
        headers={"User-Agent": UA}, timeout=15, follow_redirects=True
    ) as http:
        for i, (handle, group) in enumerate(handles):
            if i > 0:
                # Small jitter between handles makes the timing look less
                # mechanical and gives the prior handle's request a moment
                # to settle (helpful if it tripped a throttle).
                await asyncio.sleep(random.uniform(0.5, 2.0))

            # Skip the og:title scrape if any row in the dedup group already
            # has a display_name. Halves TikTok request volume once the
            # roster has names, and avoids clobbering names the user edited
            # via the iOS Edit Name sheet.
            needs_display_name = not any(r.get("display_name") for r in group)

            try:
                is_live = await fetch_is_live(handle)
            except Exception as e:  # noqa: BLE001 — one bad handle != fail run
                log.warning("handle=%s is_live check failed: %s", handle, e)
                continue

            display_name: str | None = None
            if needs_display_name:
                try:
                    display_name = await fetch_display_name(handle, http)
                except RateLimited as e:
                    log.warning("rate limited; stopping run early: %s", e)
                    break

            update: dict = {"is_live": is_live, "last_checked_at": now}
            # went_live_at marks the transition, not every poll while live.
            was_live_before = any(r["is_live"] for r in group)
            if is_live and not was_live_before:
                update["went_live_at"] = now
            if display_name:
                update["display_name"] = display_name

            sb.table("tiktok_idols").update(update).eq(
                "handle", handle
            ).execute()
            log.info(
                "handle=%s is_live=%s display_name=%s",
                handle, is_live,
                display_name or ("skipped" if not needs_display_name else "?"),
            )


if __name__ == "__main__":
    asyncio.run(main())
