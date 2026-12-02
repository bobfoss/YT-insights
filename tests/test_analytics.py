from datetime import date
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest

from yt_data_mining.analytics import analyze, duration_seconds, first_watch_facts, normalized_event, period_bounds, summarize
from yt_data_mining import database
from yt_data_mining.plugin import YTDataMiningPlugin


def event(identity, *, duration="10:00", progress=100, channel="A", video=None, day="2026-11-01", at=None, **extra):
    return normalized_event({"event_id": identity, "video_id": video or identity, "duration": duration,
                             "watch_progress_percent": progress, "channel_id": channel, "channel_title": channel,
                             "watch_date": day, "watched_at": at, **extra})


class AnalyticsTests(unittest.TestCase):
    def test_hand_calculated_time_coverage_and_fixed_share_denominator(self):
        rows = [event("one"), event("two", duration="20:00", progress=50, channel="B"),
                event("three", duration="30:00", progress=0)]
        result = analyze(rows, [], period="month", today=date(2026, 11, 15), channel="A")
        self.assertEqual(result["total"]["estimated_seconds"], 1200)
        self.assertEqual(result["total"]["estimable"], 2)
        self.assertEqual(result["total"]["watches"], 3)
        self.assertEqual(result["selected"]["estimated_seconds"], 600)
        self.assertEqual([row["share"] for row in result["channels"]], [.5, .5])
        self.assertEqual(sum(row["estimated_seconds"] or 0 for row in result["channels"]), 1200)

    def test_repeats_are_occurrences_unknown_is_not_zero_and_live_duration_is_excluded(self):
        rows = [event("one", video="same", duration="15:00"), event("two", video="same", duration="15:00")]
        summary = summarize(rows)
        self.assertEqual((summary["estimated_seconds"], summary["repeat_videos"], summary["distinct_videos"]), (1800, 1, 1))
        self.assertIsNone(summarize([event("missing", progress=0)])["estimated_seconds"])
        self.assertIsNone(event("live", broadcast_status="live")["estimate_seconds"])
        self.assertIsNone(event("duration", duration="Live")["estimate_seconds"])
        self.assertIsNone(event("invalid", progress=101)["estimate_seconds"])
        self.assertEqual(summarize([])["estimated_seconds"], 0)

    def test_periods_date_only_undated_and_content_scopes(self):
        self.assertEqual(period_bounds("week", date(2026, 3, 10)), ("2026-03-04", "2026-03-10"))
        rows = [event("dated"), event("undated", day=None), event("song", provider_id="music")]
        all_time = analyze(rows, [], period="all", today=date(2026, 11, 2), scope="all")
        self.assertEqual(all_time["total"]["watches"], 3)
        self.assertEqual(all_time["undated"]["watches"], 1)
        self.assertEqual(sum(row["estimated_seconds"] for row in all_time["daily"])+all_time["undated"]["estimated_seconds"], all_time["total"]["estimated_seconds"])
        recent = analyze(rows, [], period="week", today=date(2026, 11, 2), scope="video")
        self.assertEqual(recent["total"]["watches"], 1)
        with self.assertRaises(ValueError):
            period_bounds("custom", date(2026, 11, 2), "2026-11-03", "2026-11-04")

    def test_stream_visits_require_evidence_of_replay_after_broadcast(self):
        fields = {"video_type": "livestream", "broadcast_status": "ended", "broadcast_ended_at": "2026-11-02T01:00:00Z"}
        during = event("during", duration="20444:58:50", at="2026-11-01T12:00:00Z", **fields)
        self.assertIsNone(during["estimate_seconds"])
        self.assertEqual(summarize([during])["progress_known"], 0)
        self.assertEqual(during["progress"], 100)
        replay = event("replay", at="2026-11-02T02:00:00Z", **fields)
        self.assertEqual(replay["estimate_seconds"], 600)
        uncertain = event("coarse", day="2026-11-02", **fields)
        self.assertIsNone(uncertain["estimate_seconds"])
        later = normalized_event({"event_id": "later", "watch_date": "2026-11-02", "duration": "10:00", "watch_progress_percent": 100, **fields}, "America/Los_Angeles")
        self.assertEqual(later["estimate_seconds"], 600)
        self.assertIsNone(event("unknown", video_type="livestream")["estimate_seconds"])

    def test_first_watch_uses_full_history_and_excludes_coarse_conflicts(self):
        rows = [event("first", video="same", at="2026-11-01T12:00:00Z", upload_date="2026-11-01T10:00:00Z"),
                event("repeat", video="same", day="2026-11-02", at="2026-11-02T12:00:00Z", upload_date="2026-11-01T10:00:00Z")]
        facts = first_watch_facts(rows, "America/Los_Angeles")
        self.assertEqual(facts[0]["delay_hours"], 2)
        result = analyze(rows, facts, period="all", today=date(2026, 11, 3))
        self.assertEqual(result["channels"][0]["delay_sample"], 1)
        rows.append(event("coarse", video="same", day="2026-11-01"))
        self.assertIsNone(first_watch_facts(rows, "America/Los_Angeles")[0]["delay_hours"])
        negative = [event("early", at="2026-11-01T09:00:00Z", upload_date="2026-11-01T10:00:00Z")]
        self.assertEqual(first_watch_facts(negative, "UTC")[0]["reason"], "Watch precedes publication metadata")

    def test_duration_formats_and_unknown_channel_share(self):
        self.assertEqual(duration_seconds("2:30:00"), 9000)
        self.assertIsNone(duration_seconds("1:99"))
        rows = [event("one", channel=""), event("two", channel="B")]
        result = analyze(rows, [], period="all", today=date(2026, 11, 1))
        self.assertEqual({row["id"]: row["share"] for row in result["channels"]}, {"__unknown__": .5, "B": .5})

    def test_first_watch_respects_content_scope(self):
        rows = [event("music", video="same", provider_id="music", at="2026-11-01T11:00:00Z", upload_date="2026-11-01T10:00:00Z"),
                event("video", video="same", at="2026-11-01T14:00:00Z", upload_date="2026-11-01T10:00:00Z")]
        facts = first_watch_facts(rows, "UTC")
        for scope, delay in (("video", 4), ("music", 1), ("all", 1)):
            result = analyze(rows, facts, period="all", today=date(2026, 11, 2), scope=scope)
            self.assertEqual(result["channels"][0]["delay_hours"], delay)
            self.assertEqual(result["channels"][0]["delay_sample"], 1)


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.snapshot = {"rows": [{"event_id": "one", "video_id": "abcdefghijk", "duration": "10:00", "watch_progress_percent": 20,
                                   "watch_date": "2026-11-01"}], "complete": True, "errors": [], "timezone": "UTC", "revision": "one", "as_of": "2026-11-02T00:00:00Z"}
        context = SimpleNamespace(plugin_config={}, resolve_path=lambda value: self.root/"config.json",
                                  library_history_snapshot=lambda **kwargs: self.snapshot)
        self.plugin = YTDataMiningPlugin()
        self.plugin.start(context)

    def test_complete_refresh_replaces_progress_partial_failure_preserves_cache(self):
        self.assertTrue(self.plugin.refresh(force=True))
        self.assertEqual(self.plugin._rows[0]["estimate_seconds"], 120)
        self.snapshot["rows"][0]["watch_progress_percent"] = 80
        self.snapshot["revision"] = "two"
        self.assertTrue(self.plugin.refresh(force=True))
        self.assertEqual(len(self.plugin._rows), 1)
        self.assertEqual(self.plugin._rows[0]["estimate_seconds"], 480)
        self.snapshot["complete"] = False
        self.snapshot["rows"] = []
        self.assertFalse(self.plugin.refresh(force=True))
        self.assertEqual(len(database.read_cache(self.plugin.db_path)[0]), 1)
        self.assertIn("incomplete", self.plugin.status()["lastError"])
        self.snapshot.update(complete=True, revision="three")
        self.assertTrue(self.plugin.refresh(force=True))
        self.assertEqual(database.read_cache(self.plugin.db_path)[0], [])

    def test_cancellation_and_atomic_invalid_replacement_keep_previous_rows(self):
        self.plugin.refresh(force=True)
        self.snapshot["revision"] = "two"
        with self.assertRaises(InterruptedError):
            self.plugin.refresh(force=True, stop_requested=lambda: True)
        rows = self.plugin._rows
        with self.assertRaises(Exception):
            database.replace_cache(self.plugin.db_path, [rows[0], rows[0]], [], {})
        self.assertEqual(len(database.read_cache(self.plugin.db_path)[0]), 1)

    def test_cache_reopen_and_future_schema_protection(self):
        self.plugin.refresh(force=True)
        database.initialize(self.plugin.db_path)
        self.assertEqual(len(database.read_cache(self.plugin.db_path)[0]), 1)
        with database.connection(self.plugin.db_path) as conn:
            conn.execute("PRAGMA user_version=99")
        with self.assertRaises(ValueError):
            database.initialize(self.plugin.db_path)

    def test_browser_assets_return_mime_before_body(self):
        for name, mime, prefix in (("browser.js", "text/javascript", b"(() =>"), ("browser.css", "text/css", b".ytdm-page")):
            content_type, body = self.plugin.handle_browser_asset(name)
            self.assertTrue(content_type.startswith(mime))
            self.assertTrue(body.startswith(prefix))

    def test_obsolete_method_waits_for_complete_rebuild(self):
        self.plugin.refresh(force=True)
        with database.connection(self.plugin.db_path) as conn:
            database.write_metadata(conn, {"method_version": 0})
        self.plugin.start(self.plugin.context)
        self.assertEqual(self.plugin._rows, [])
        self.snapshot["complete"] = False
        self.assertFalse(self.plugin.refresh(force=True))
        self.assertEqual(len(database.read_cache(self.plugin.db_path)[0]), 1)
        self.snapshot["complete"] = True
        self.assertTrue(self.plugin.refresh(force=True))
        self.assertEqual(len(self.plugin._rows), 1)

    def test_invalid_queries_and_card_summaries_do_not_collect(self):
        self.plugin.context.library_history_snapshot = lambda **kwargs: self.fail("Unexpected collection")
        self.assertEqual(self.plugin.handle_api("GET", "channel-summaries", {"id": ["A"]}), (200, {"summaries": {}}))
        code, body = self.plugin.handle_api("GET", "analysis", {"period": ["nonsense"]})
        self.assertEqual(code, 400)
        self.assertIn("Unknown period", body["error"])


if __name__ == "__main__":
    unittest.main()
