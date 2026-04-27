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


async def fetch_display_name(handle: str, http: httpx.AsyncClient) -> str | None:
    """Best-effort scrape of the TikTok profile page's og:title meta tag.
    The tag looks like: '<DisplayName> (@<handle>) | TikTok'. Returns None
    on any failure — a missing display name should never break the run."""
    try:
        r = await http.get(f"https://www.tiktok.com/@{handle.lstrip('@')}")
        if r.status_code != 200:
            return None
        m = re.search(
            r'<meta property="og:title" content="([^|"]+?)\s*\(@', r.text
        )
        return m.group(1).strip() if m else None
    except Exception as e:  # noqa: BLE001 — defensive: never abort the run
        log.debug("display_name fetch failed for %s: %s", handle, e)
        return None


async def check_handle(
    handle: str, http: httpx.AsyncClient
) -> tuple[bool, str | None]:
    unique_id = handle if handle.startswith("@") else f"@{handle}"
    client = TikTokLiveClient(unique_id=unique_id)
    is_live = await client.is_live()
    display_name = await fetch_display_name(handle, http)
    return is_live, display_name


async def main() -> None:
    sb: Client = create_client(SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY)
    rows = (
        sb.table("tiktok_idols")
        .select("handle, is_live, display_name")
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

    async with httpx.AsyncClient(
        headers={"User-Agent": UA}, timeout=15, follow_redirects=True
    ) as http:
        for handle, group in by_handle.items():
            try:
                is_live, display_name = await check_handle(handle, http)
            except Exception as e:  # noqa: BLE001 — one bad handle != fail run
                log.warning("handle=%s check failed: %s", handle, e)
                continue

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
                handle, is_live, display_name or "?",
            )


if __name__ == "__main__":
    asyncio.run(main())
