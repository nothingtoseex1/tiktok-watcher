# tiktok-watcher

Polls TikTok for the creators in `public.tiktok_idols` (Supabase, in the sibling `hobbydb` repo) and updates their live status. Runs on GitHub Actions cron every 5 minutes. The iOS app in the sibling `hobby` repo reads from the same table to render red/green dots.

## Requirements

- Python 3.12+
- A Supabase project with the `tiktok_idols` table (see `hobbydb` repo migrations).

## GitHub Secrets

Set these in the repo settings (Settings → Secrets and variables → Actions):

- `SUPABASE_URL` — your project URL.
- `SUPABASE_SERVICE_ROLE_KEY` — service role key. **Never commit this.** It bypasses RLS so the watcher can update rows.

## Local run

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
export SUPABASE_URL=https://YOUR_PROJECT.supabase.co
export SUPABASE_SERVICE_ROLE_KEY=eyJ...
python watcher.py
```

## What the cron does

1. `select distinct handle from tiktok_idols`.
2. For each unique handle, checks TikTok via `TikTokLive.is_live()` and best-effort scrapes `og:title` for the display name.
3. Updates every row with that handle: `is_live`, `last_checked_at`, optionally `went_live_at` (offline→live transitions only), optionally `display_name`.

Failures on a single handle are logged and skipped — one bad creator never fails the run.
