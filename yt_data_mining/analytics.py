"""Deterministic occurrence-level calculations; no network or host imports."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from statistics import median
from typing import Any, Iterable
from zoneinfo import ZoneInfo

METHOD_VERSION = 2


def duration_seconds(value: Any) -> int | None:
    text = str(value or "").strip()
    if not re.fullmatch(r"\d+(?::\d{1,2}){1,2}", text):
        return None
    parts = [int(part) for part in text.split(":")]
    if any(part >= 60 for part in parts[1:]):
        return None
    seconds = 0
    for part in parts:
        seconds = seconds * 60 + part
    return seconds if seconds > 0 else None


def exact_instant(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed if parsed.tzinfo is not None else None
    except (ValueError, TypeError):
        return None


def normalized_event(row: dict[str, Any], timezone_name: str = "UTC") -> dict[str, Any]:
    duration = duration_seconds(row.get("duration"))
    raw_progress = row.get("watch_progress_percent")
    progress = raw_progress if type(raw_progress) is int and 1 <= raw_progress <= 100 else None
    stream = row.get("video_type") == "livestream" or row.get("broadcast_status") in {"live", "upcoming", "ended"}
    replay = False
    if stream and row.get("broadcast_status") not in {"live", "upcoming"}:
        ended = exact_instant(row.get("broadcast_ended_at"))
        watched = exact_instant(row.get("watched_at"))
        if ended:
            replay = watched >= ended if watched else (row.get("watch_date") or "") > ended.astimezone(ZoneInfo(timezone_name)).date().isoformat()
    progress_usable = progress is not None and (not stream or replay)
    exclusion = ""
    if stream and not replay:
        exclusion = "Livestream viewing time unknown"
    elif progress is None:
        exclusion = "Progress unknown" if raw_progress in (None, 0) else "Invalid progress"
    elif duration is None:
        exclusion = "Duration unavailable"
    return {"event_id": row["event_id"], "video_id": row.get("video_id") or "",
            "title": row.get("title") or "", "channel_id": row.get("channel_id") or "",
            "channel_title": row.get("channel_title") or "Unknown channel",
            "watch_date": row.get("watch_date") or None, "watched_at": row.get("watched_at") or None,
            "time_precision": row.get("time_precision") or "unknown",
            "duration_seconds": duration, "progress": progress, "progress_usable": progress_usable,
            "estimate_seconds": duration * progress / 100 if not exclusion else None,
            "exclusion": exclusion, "kind": "music" if row.get("provider_id") == "music" else "video",
            "video_type": row.get("video_type") or "", "upload_date": row.get("upload_date") or "",
            "observed_at": row.get("observed_at") or None,
            "duration_source": row.get("duration_source") or "unknown"}


def first_watch_facts(rows: Iterable[dict[str, Any]], timezone_name: str) -> list[dict[str, Any]]:
    groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    zone = ZoneInfo(timezone_name)
    for row in rows:
        if row["video_id"]:
            groups[(row["video_id"], row["kind"])].append(row)
            groups[(row["video_id"], "all")].append(row)
    result = []
    for (video_id, kind), events in groups.items():
        item = events[0]
        publication = exact_instant(item["upload_date"])
        published_date = publication.astimezone(zone).date().isoformat() if publication else ""
        if not published_date:
            try:
                published_date = date.fromisoformat(item["upload_date"]).isoformat()
            except ValueError:
                continue
        exact = [instant for event in events if (instant := exact_instant(event["watched_at"]))]
        coarse = [event["watch_date"] for event in events if not event["watched_at"] and event["watch_date"]]
        first = min(exact) if exact else None
        delay = None
        reason = "Exact timestamp unavailable"
        if first and publication:
            if coarse and min(coarse) <= first.astimezone(zone).date().isoformat():
                reason = "Earlier date-only watch"
            elif first < publication:
                reason = "Watch precedes publication metadata"
            else:
                delay = (first - publication).total_seconds() / 3600
                reason = ""
        result.append({"fact_id": f"{kind}:{video_id}", "video_id": video_id, "channel_id": item["channel_id"],
                       "kind": kind,
                       "published_date": published_date, "delay_hours": delay, "reason": reason})
    return result


def period_bounds(period: str, today: date, start: str = "", end: str = "") -> tuple[str, str]:
    if period == "all":
        return "", today.isoformat()
    if period == "custom":
        first, last = date.fromisoformat(start), date.fromisoformat(end)
        if first > last or last > today:
            raise ValueError("Choose a valid date range ending today or earlier")
        return first.isoformat(), last.isoformat()
    days = {"week": 7, "month": 30, "year": 365}.get(period)
    if days is None:
        raise ValueError("Unknown period")
    return (today - timedelta(days=days - 1)).isoformat(), today.isoformat()


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    eligible = [row for row in rows if row["estimate_seconds"] is not None]
    progress = [row["progress"] for row in rows if row["progress_usable"]]
    identities = Counter(row["video_id"] for row in rows if row["video_id"])
    return {"watches": len(rows), "distinct_videos": len(identities), "estimable": len(eligible),
            "estimated_seconds": sum(row["estimate_seconds"] for row in eligible) if eligible else (None if rows else 0),
            "progress_known": len(progress), "complete": sum(value == 100 for value in progress),
            "near_end": sum(value >= 90 for value in progress),
            "mean_progress": sum(progress) / len(progress) if progress else None,
            "repeat_videos": sum(count >= 2 for count in identities.values()),
            "exclusions": dict(Counter(row["exclusion"] for row in rows if row["exclusion"]))}


def analyze(rows: list[dict[str, Any]], first_watches: list[dict[str, Any]], *,
            period: str, today: date, scope: str = "video", start: str = "", end: str = "",
            channel: str = "", sort: str = "time", bucket: str = "", offset: int = 0) -> dict[str, Any]:
    if scope not in {"video", "music", "all", "short", "livestream"}:
        raise ValueError("Unknown content scope")
    first, last = period_bounds(period, today, start, end)
    def matches(row: dict[str, Any]) -> bool:
        if scope == "all":
            return True
        if scope in {"video", "music"}:
            return row["kind"] == scope
        return row["kind"] == "video" and row["video_type"] == scope
    population = [row for row in rows if matches(row) and
                  ((row["watch_date"] and (not first or row["watch_date"] >= first) and row["watch_date"] <= last)
                   or (not row["watch_date"] and period == "all"))]
    total = summarize(population)
    selected = [row for row in population if not channel or (row["channel_id"] or "__unknown__") == channel]
    daily: dict[str, list[dict[str, Any]]] = defaultdict(list)
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in selected:
        if row["watch_date"]:
            daily[row["watch_date"]].append(row)
    for row in population:
        groups[row["channel_id"] or "__unknown__"].append(row)
    timing: dict[str, list[dict[str, Any]]] = defaultdict(list)
    allowed_ids = {row["video_id"] for row in rows if matches(row)}
    for fact in first_watches:
        if fact["kind"] == (scope if scope in {"music", "all"} else "video") and fact["video_id"] in allowed_ids and (not first or fact["published_date"] >= first) and fact["published_date"] <= last:
            timing[fact["channel_id"] or "__unknown__"].append(fact)
    channel_rows = []
    for identity, values in groups.items():
        summary = summarize(values)
        facts = timing.get(identity, [])
        delays = [fact["delay_hours"] for fact in facts if fact["delay_hours"] is not None]
        summary.update({"id": identity, "title": values[0]["channel_title"] if identity != "__unknown__" else "Unknown channel",
                        "share": summary["estimated_seconds"] / total["estimated_seconds"]
                        if summary["estimable"] and total["estimated_seconds"] else None,
                        "delay_hours": median(delays) if delays else None, "delay_sample": len(delays),
                        "release_sample": len(facts), "within_day": sum(value <= 24 for value in delays),
                        "within_week": sum(value <= 168 for value in delays),
                        "timing_exclusions": dict(Counter(fact["reason"] for fact in facts if fact["reason"]))})
        channel_rows.append(summary)
    keys = {"time": lambda row: -(row["estimated_seconds"] or 0), "watches": lambda row: -row["watches"],
            "delay": lambda row: row["delay_hours"] if row["delay_hours"] is not None else float("inf"),
            "repeats": lambda row: -row["repeat_videos"] / max(row["distinct_videos"], 1),
            "completion": lambda row: -row["complete"] / row["progress_known"] if row["progress_known"] else 1,
            "title": lambda row: row["title"].casefold()}
    if sort not in keys:
        raise ValueError("Unknown channel sort")
    channel_rows.sort(key=lambda row: (keys[sort](row), row["title"].casefold(), row["id"]))
    monthly: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for day, values in daily.items():
        monthly[day[:7]].extend(values)
    detail = selected if not bucket else [row for row in selected if
              (not row["watch_date"] if bucket == "undated" else (row["watch_date"] or "").startswith(bucket))]
    detail.sort(key=lambda row: (row["watch_date"] or "", row["watched_at"] or "", row["event_id"]), reverse=True)
    offset = max(0, offset)
    return {"period": period, "start": first, "end": last, "today": today.isoformat(), "scope": scope,
            "first_date": min(daily, default=last), "total": total, "selected": summarize(selected),
            "undated": summarize([row for row in selected if not row["watch_date"]]),
            "daily": [{"date": day, **summarize(values)} for day, values in sorted(daily.items())],
            "monthly": [{"date": month, **summarize(values)} for month, values in sorted(monthly.items())],
            "channels": channel_rows, "detail": {"total": len(detail), "offset": offset, "limit": 50,
                                                   "rows": detail[offset:offset + 50]},
            "method_version": METHOD_VERSION}
