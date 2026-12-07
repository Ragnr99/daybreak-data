# daybreak-data

Static data for the web version of Daybreak (a news reader that shows how left and right outlets cover the same story).
This repo only holds the exporter and its output. Nothing here is personal data.

## How it works
- A GitHub Action (`.github/workflows/update.yml`) runs every 30 minutes and on demand (Actions tab, Run workflow).
- It runs `export_web.py`, which fetches the news feeds, groups stories, and writes JSON:
  `articles.json`, `insights.json` (hot, blindspots, read-across, story sides), `markets.json`, `meta.json`.
- The JSON goes to the **`data` branch** (one commit that is replaced each run, so the repo never grows).
  The web app reads it from `https://raw.githubusercontent.com/Ragnr99/daybreak-data/data/<file>.json`.
- Content: headlines, 200 character summaries and links, the same as the desktop app shows.

## Keeping it alive without anyone watching
- Each run writes `heartbeat.txt` on the data branch, so there is always real push activity.
- Each run also calls `gh workflow enable`, which re-enables the schedule if GitHub ever switched it off
  (GitHub disables scheduled workflows after 60 days of no repo activity).
- A broken run never overwrites good data: the export refuses to write when it fetched too little,
  a validation step checks the JSON, and on failure only the heartbeat is published. The run then shows red
  and GitHub emails the owner. The web app shows "news refresh is delayed" if the data is over 6 hours old.

## Vendored code: keep in sync
`export_web.py`, `news.py`, `cluster.py`, `stocks.py`, `market_health.py` and `ratings.json` are copies from the
`daily-news` project. When those change there, run `py -3.10 tools/sync_data_repo.py <path to this repo>` in
daily-news and push, or the web version drifts from the desktop app.
