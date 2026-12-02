"""Optional Insights page and local-only analytical refresh."""

from __future__ import annotations

import json
import threading
import time
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from . import __version__, database
from .analytics import METHOD_VERSION, analyze, first_watch_facts, normalized_event


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class YTInsightsPlugin:
    plugin_id = "data_mining"
    plugin_name = "YT Insights"
    plugin_version = __version__
    plugin_api_version = 2
    required_host_features = {"library_history_snapshot_v1", "browser_pages_v1", "browser_page_paths_v1", "plugin_json_mutations_v1"}
    capabilities = {"insights", "worker_processes"}
    browser_page = {"label": "Insights", "path": "/insights"}
    browser_assets = ({"path": "browser.js", "type": "script"}, {"path": "browser.css", "type": "style"})

    def start(self, context: Any) -> None:
        self.context = context
        self.config_path = context.resolve_path(context.plugin_config.get("config") or
                                                "plugin-data/data_mining/yt_data_mining.config.json")
        config = {"database": "yt_data_mining.sqlite3", "refresh_interval_seconds": 300}
        if self.config_path.exists():
            config.update(json.loads(self.config_path.read_text(encoding="utf-8-sig")))
        else:
            self.config_path.parent.mkdir(parents=True, exist_ok=True)
            self.config_path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
        configured_path = Path(config["database"])
        self.db_path = configured_path if configured_path.is_absolute() else self.config_path.parent / configured_path
        self.refresh_interval = max(30, min(3600, int(config["refresh_interval_seconds"])))
        database.initialize(self.db_path)
        self._lock = threading.RLock()
        self._refresh_lock = threading.Lock()
        self._meta = database.metadata(self.db_path)
        self._rows, self._first = database.read_cache(self.db_path)
        if self._meta.get("as_of") and self._meta.get("method_version") != METHOD_VERSION:
            self._rows, self._first = [], []
            self._meta = {"last_error": "Analysis method changed; refresh local analysis to rebuild the cache."}
        self._responses: OrderedDict[tuple[Any, ...], dict[str, Any]] = OrderedDict()
        self._last_attempt = 0.0

    def status(self) -> dict[str, Any]:
        with self._lock:
            return {"state": "ready", "cacheReady": bool(self._meta.get("as_of")),
                    "asOf": self._meta.get("as_of"), "lastError": self._meta.get("last_error", ""),
                    "adminMetrics": [{"id": "events", "label": "Cached watches", "value": len(self._rows), "format": "integer"}]}

    def worker_processes(self) -> tuple[dict[str, Any], ...]:
        return ({"id": "refresh", "name": "Rebuild watch insights", "service": "local", "max_in_flight": 1,
                 "description": "Rebuild local analysis from existing library history. No YouTube requests.",
                 "hooks": ["library_update"], "admin_surface": "advanced", "button_label": "Rebuild insights"},)

    def plan_worker(self, worker_id: str, context: Any, params: dict[str, Any]) -> list[dict[str, str]]:
        if worker_id != "refresh":
            raise KeyError(worker_id)
        return [{"task_id": "history-cache", "title": "Rebuild local watch insights"}]

    def run_worker(self, worker_id: str, task: dict[str, Any], runtime: Any) -> dict[str, Any]:
        if worker_id != "refresh":
            raise KeyError(worker_id)
        try:
            success = self.refresh(force=True, stop_requested=runtime.stop_requested)
        except InterruptedError:
            from yt_library.plugins import PluginWorkerStopped
            raise PluginWorkerStopped("Insights rebuild stopped; previous analysis retained") from None
        return {"outcome": "complete" if success else "partial", "processed": len(self._rows),
                "message": "Local analysis refreshed" if success else self._meta.get("last_error", "Refresh unavailable")}

    def refresh(self, *, force: bool = False, stop_requested: Any = None) -> bool:
        stop = stop_requested or (lambda: False)
        with self._refresh_lock:
            if not force and time.monotonic() - self._last_attempt < self.refresh_interval:
                return not self._meta.get("last_error")
            self._last_attempt = time.monotonic()
            try:
                snapshot = self.context.library_history_snapshot(stop_requested=stop)
                if not snapshot["complete"]:
                    raise RuntimeError("History export is incomplete; previous analysis retained. " +
                                       " ".join(error.get("message", "") for error in snapshot.get("errors", [])))
                new_meta = {"as_of": snapshot["as_of"], "timezone": snapshot["timezone"],
                            "revision": snapshot["revision"], "method_version": METHOD_VERSION,
                            "last_error": "", "checked_at": utc_now()}
                with self._lock:
                    unchanged = self._meta.get("revision") == snapshot["revision"] and self._meta.get("method_version") == METHOD_VERSION
                if unchanged:
                    with database.connection(self.db_path) as conn:
                        database.write_metadata(conn, new_meta)
                    with self._lock:
                        self._meta = new_meta
                        self._responses.clear()
                    return True
                events = []
                for index, row in enumerate(snapshot["rows"]):
                    if index % 1000 == 0 and stop():
                        raise InterruptedError("Insights rebuild stopped")
                    events.append(normalized_event(row, snapshot["timezone"]))
                first = first_watch_facts(events, snapshot["timezone"])
                if stop():
                    raise InterruptedError("Insights rebuild stopped")
                database.replace_cache(self.db_path, events, first, new_meta)
                with self._lock:
                    self._rows, self._first, self._meta = events, first, new_meta
                    self._responses.clear()
                return True
            except InterruptedError:
                raise
            except Exception as exc:
                message = str(exc) if isinstance(exc, RuntimeError) else "Local history could not be refreshed; previous analysis retained."
                with database.connection(self.db_path) as conn:
                    database.write_metadata(conn, {"last_error": message, "checked_at": utc_now()})
                with self._lock:
                    self._meta = {**self._meta, "last_error": message}
                    self._responses.clear()
                return False

    def analysis(self, query: dict[str, list[str]], *, refresh: bool = True) -> dict[str, Any]:
        if refresh:
            self.refresh()
        get = lambda key, default="": str((query.get(key) or [default])[0])
        options = {"period": get("period", "year"), "scope": get("scope", "video"), "start": get("start"),
                   "end": get("end"), "channel": get("channel"), "sort": get("sort", "time"),
                   "bucket": get("bucket"), "offset": int(get("offset", "0"))}
        with self._lock:
            meta = dict(self._meta)
            rows, first = self._rows, self._first
            today = datetime.now(ZoneInfo(meta.get("timezone") or "UTC")).date()
            key = (meta.get("revision"), today.isoformat(), *options.values())
            if key in self._responses:
                self._responses.move_to_end(key)
                return self._responses[key]
        result = analyze(rows, first, today=today, **options)
        result.update({"cache": meta, "timezone": meta.get("timezone") or "UTC", "cache_ready": bool(meta.get("as_of"))})
        with self._lock:
            if self._meta == meta:
                self._responses[key] = result
                while len(self._responses) > 12:
                    self._responses.popitem(last=False)
        return result

    def handle_api(self, method: str, path: str, query: dict[str, list[str]]) -> tuple[int, dict[str, Any]] | None:
        if method != "GET":
            return None
        try:
            if path == "analysis":
                return 200, self.analysis(query)
            if path == "channel-summaries":
                ids = set(query.get("id", []))
                if len(ids) > 500:
                    return 400, {"error": "At most 500 channel IDs are supported"}
                if not self._meta.get("as_of"):
                    return 200, {"summaries": {}}
                result = self.analysis({"period": ["month"], "scope": ["video"]}, refresh=False)
                return 200, {"summaries": {row["id"]: row for row in result["channels"] if row["id"] in ids},
                             "as_of": result["cache"].get("as_of"), "warning": result["cache"].get("last_error", "")}
        except (ValueError, TypeError) as exc:
            return 400, {"error": str(exc)}
        return None

    def handle_api_request(self, method: str, path: str, query: dict[str, list[str]], body: dict[str, Any]) -> tuple[int, dict[str, Any]] | None:
        if method == "POST" and path == "refresh":
            self.refresh(force=True)
            return self.handle_api("GET", "analysis", query)
        return None

    def handle_browser_asset(self, path: str) -> tuple[str, bytes] | None:
        content_type = {"browser.js": "text/javascript; charset=utf-8", "browser.css": "text/css; charset=utf-8"}.get(path)
        if content_type:
            return content_type, Path(__file__).with_name(path).read_bytes()
        return None

    def shutdown(self) -> None:
        pass


def create_plugin() -> YTInsightsPlugin:
    return YTInsightsPlugin()
