# Repo layout

This repo is the **TikTok Lives watcher**: a small Python script that runs on GitHub Actions cron every 5 minutes and updates live status in Supabase.

Sibling repos:

- `../hobbydb` — Supabase project (migrations + edge functions). The `tiktok_idols` table this watcher writes to lives there.
- `../hobby` — iOS / web apps. The Lives view reads from the same `tiktok_idols` table.

Public repo by design — keeps GitHub Actions minutes free. No secrets in code; `SUPABASE_URL` and `SUPABASE_SERVICE_ROLE_KEY` are GitHub Secrets.
