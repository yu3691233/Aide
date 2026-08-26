"""Daily generation quota rules for registered web targets."""

from __future__ import annotations

import datetime as _datetime
from typing import Any, MutableMapping


DAILY_LIMIT_REASON = "daily_generation_limit"


def _positive_int(value: Any) -> int | None:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def daily_generation_limit(target: MutableMapping[str, Any]) -> int | None:
    """Return an explicit limit, or Dreamina's free-account default of one."""
    explicit = _positive_int(target.get("daily_generation_limit"))
    if explicit is not None:
        return explicit
    platform = str(target.get("platform_id") or target.get("platform_config_id") or "").lower()
    tier = str(target.get("account_tier") or "free").lower()
    if platform == "dreamina" and tier != "vip":
        return 1
    return None


def apply_daily_generation_quota(
    target: MutableMapping[str, Any],
    *,
    today: str | None = None,
) -> bool:
    """Normalize today's count and derive availability without overriding manual locks."""
    changed = False
    current_day = today or _datetime.date.today().isoformat()
    limit = daily_generation_limit(target)

    if limit is not None and target.get("daily_generation_limit") != limit:
        target["daily_generation_limit"] = limit
        changed = True

    if target.get("count_date") != current_day:
        if target.get("daily_count") != 0:
            target["daily_count"] = 0
            changed = True
        target["count_date"] = current_day
        changed = True
        if target.get("quota_reason") == DAILY_LIMIT_REASON:
            target["quota_status"] = "has_quota"
            target.pop("quota_reason", None)
            changed = True

    try:
        count = max(0, int(target.get("daily_count") or 0))
    except (TypeError, ValueError):
        count = 0
        target["daily_count"] = 0
        changed = True

    if limit is not None and count >= limit:
        if target.get("quota_status") != "no_quota":
            target["quota_status"] = "no_quota"
            changed = True
        if target.get("quota_reason") != DAILY_LIMIT_REASON:
            target["quota_reason"] = DAILY_LIMIT_REASON
            changed = True
    elif target.get("quota_reason") == DAILY_LIMIT_REASON:
        target["quota_status"] = "has_quota"
        target.pop("quota_reason", None)
        changed = True
    elif not target.get("quota_status"):
        target["quota_status"] = "has_quota"
        changed = True

    return changed
