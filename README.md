# YT Insights (YTI)

An optional Python plugin for YT Library. Insights combines a watch-activity
calendar, estimated content time, channel shares, observed completion, first-watch
delay, and repeated visits. It reads existing reconciled History through the
host; it never opens the library database or makes YouTube/AI requests.

## Calculation rules

Estimated watch time is video duration multiplied by the saved progress for that
particular history occurrence. Unknown progress is excluded and coverage is
shown as a count of usable occurrences. Seeking, playback speed, and resumed
sessions mean this is not measured elapsed viewing time or a bound on it.
Repeated entries remain separate visits; they are not proof of full rewatches.

Channel shares retain the complete selected period/content denominator even
when a channel is selected. Missing evidence is not zero. Video/Music overlap
uses the host's one-to-one History reconciliation. Undated records appear only
in All time and separately from the calendar. Hourly delay uses exact timestamps
and is provisional because stored publication metadata can reflect upload time.
Earlier date-only watches and conflicting timestamps are excluded from it.

Livestream progress can represent the live edge. Stream visits enter time and
completion estimates only when a saved exact watch is after broadcast end, or
its date is later than the end's local date. Uncertain live visits remain in
watch counts with their reported progress and an exclusion reason.

The local cache is rebuilt atomically from complete exports. Failed/partial
exports retain the previous cache and show a warning. Opening Insights refreshes
stale analysis locally (at most once per five minutes by default); Refresh
analysis forces that local refresh without starting the host worker queue.
Advanced Admin also exposes a shared-queue rebuild process for scheduled Update
work. Card summaries use the existing cache and do not trigger a full refresh.

## Installation

Install this package into the host's Python environment:

```powershell
& '..\YT Library\.venv\Scripts\python.exe' -m pip install -e .
```

Configure `plugins.data_mining` in `yt_library.config.json` with `enabled: true`
and a plugin-owned `config` path, then restart via the host's
`scripts\service.ps1`. The page appears as Meta → Insights at `/insights`.
The former `/data_mining` page URL is removed. The legacy
`data_mining` plugin ID, `yt-data-mining` distribution, `yt_data_mining` package,
and storage names remain stable to preserve configuration, preferences, caches,
and queued work through the rename from YT Data Mining.
Runtime preferences are namespaced in the host configuration. Runtime JSON and
SQLite files are local-only and ignored by Git.

Required host features: `library_history_snapshot_v1`, `browser_pages_v1`, `browser_page_paths_v1`, and
`plugin_json_mutations_v1`. Host Python/browser API version: 2.

## Verification

Use the host venv for `python -m unittest discover -s tests -v`, compilation, and
`python -m ruff check .`; run Node syntax/browser checks and `git diff --check`.
The test suite uses synthetic local data only.

Channel upload inventories, AI/OpenAI access, and discovery are deferred.
Licensed GPL-3.0-or-later; see LICENSE.
