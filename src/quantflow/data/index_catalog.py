"""Built-in index watchlist catalog, rebalancing calendar, and refresh orchestration."""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Optional

import yaml


@dataclass(frozen=True)
class IndexSpec:
    """Metadata and rebalancing cadence for a built-in index watchlist."""

    filename: str
    display_name: str
    market: str
    market_label: str
    source_key: str
    schedule_type: str
    max_age_days: int
    schedule_label: str


INDEX_CATALOG: Dict[str, IndexSpec] = {
    "hushen_300.yaml": IndexSpec(
        filename="hushen_300.yaml",
        display_name="沪深300",
        market="CN",
        market_label="A股指数",
        source_key="000300",
        schedule_type="cn_semiannual",
        max_age_days=180,
        schedule_label="每半年调样（6月/12月中旬）",
    ),
    "zhongzheng_500.yaml": IndexSpec(
        filename="zhongzheng_500.yaml",
        display_name="中证500",
        market="CN",
        market_label="A股指数",
        source_key="000905",
        schedule_type="cn_semiannual",
        max_age_days=180,
        schedule_label="每半年调样（6月/12月中旬）",
    ),
    "zhongzheng_1000.yaml": IndexSpec(
        filename="zhongzheng_1000.yaml",
        display_name="中证1000",
        market="CN",
        market_label="A股指数",
        source_key="000852",
        schedule_type="cn_semiannual",
        max_age_days=180,
        schedule_label="每半年调样（6月/12月中旬）",
    ),
    "chuangyeban.yaml": IndexSpec(
        filename="chuangyeban.yaml",
        display_name="创业板指",
        market="CN",
        market_label="A股指数",
        source_key="399006",
        schedule_type="cn_semiannual",
        max_age_days=180,
        schedule_label="每半年调样（6月/12月中旬）",
    ),
    "sp_500.yaml": IndexSpec(
        filename="sp_500.yaml",
        display_name="S&P 500",
        market="US",
        market_label="美股指数",
        source_key="S&P 500",
        schedule_type="us_quarterly",
        max_age_days=90,
        schedule_label="每季度调样（3/6/9/12月下旬）",
    ),
    "nasdaq_100.yaml": IndexSpec(
        filename="nasdaq_100.yaml",
        display_name="Nasdaq 100",
        market="US",
        market_label="美股指数",
        source_key="Nasdaq 100",
        schedule_type="us_annual_dec",
        max_age_days=90,
        schedule_label="每年调样（12月下旬）+ 不定期微调",
    ),
    "djia.yaml": IndexSpec(
        filename="djia.yaml",
        display_name="DJIA",
        market="US",
        market_label="美股指数",
        source_key="DJIA",
        schedule_type="us_adhoc",
        max_age_days=90,
        schedule_label="不定期按需调样（建议每季度核对）",
    ),
}


def is_index_watchlist(filename: str) -> bool:
    """Return True if filename is one of the built-in index watchlists."""
    return Path(filename).name in INDEX_CATALOG


def _nth_weekday_of_month(year: int, month: int, weekday: int, n: int) -> date:
    """Return the n-th occurrence (1-indexed) of weekday (Mon=0..Sun=6) in month."""
    first_weekday, days_in_month = calendar.monthrange(year, month)
    day = 1 + (weekday - first_weekday) % 7 + (n - 1) * 7
    if day > days_in_month:
        day -= 7
    return date(year, month, day)


def _schedule_effective_dates_for_year(schedule_type: str, year: int) -> list[date]:
    if schedule_type == "cn_semiannual":
        # 2nd Friday of June / December + 3 days => following Monday effective session
        return [
            _nth_weekday_of_month(year, month, calendar.FRIDAY, 2) + timedelta(days=3)
            for month in (6, 12)
        ]
    if schedule_type == "us_quarterly":
        # 3rd Friday of Mar/Jun/Sep/Dec + 3 days => Monday effective open
        return [
            _nth_weekday_of_month(year, month, calendar.FRIDAY, 3) + timedelta(days=3)
            for month in (3, 6, 9, 12)
        ]
    if schedule_type == "us_annual_dec":
        return [_nth_weekday_of_month(year, 12, calendar.FRIDAY, 3) + timedelta(days=3)]
    return []


def get_rebalance_window(
    schedule_type: str, today: date
) -> tuple[Optional[date], Optional[date]]:
    """Return (last_effective_date <= today, next_effective_date > today)."""
    if schedule_type == "us_adhoc":
        return None, None

    candidates: list[date] = []
    for yr in (today.year - 1, today.year, today.year + 1):
        candidates.extend(_schedule_effective_dates_for_year(schedule_type, yr))
    if not candidates:
        return None, None

    candidates.sort()
    past_or_today = [d for d in candidates if d <= today]
    future = [d for d in candidates if d > today]
    last_date = past_or_today[-1] if past_or_today else None
    next_date = future[0] if future else None
    return last_date, next_date


def parse_updated_at(
    raw_value: Any, fallback_mtime: Optional[float] = None
) -> Optional[datetime]:
    """Parse YAML updated_at value (or fallback file mtime) into UTC datetime."""
    if isinstance(raw_value, datetime):
        dt = raw_value
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    if isinstance(raw_value, date):
        return datetime(raw_value.year, raw_value.month, raw_value.day, tzinfo=timezone.utc)
    if isinstance(raw_value, str) and raw_value.strip():
        text = raw_value.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(text)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
        except ValueError:
            pass
    if fallback_mtime is not None:
        return datetime.fromtimestamp(fallback_mtime, tz=timezone.utc)
    return None


def build_watchlist_metadata(
    filename: str,
    data: Optional[dict],
    filepath: Optional[Path] = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Build classification, read-only, and freshness metadata for a watchlist."""
    basename = Path(filename).name
    spec = INDEX_CATALOG.get(basename)
    data_dict = data if isinstance(data, dict) else {}
    mtime = filepath.stat().st_mtime if filepath is not None and filepath.exists() else None
    updated_dt = parse_updated_at(data_dict.get("updated_at"), fallback_mtime=mtime)
    updated_iso = updated_dt.strftime("%Y-%m-%dT%H:%M:%SZ") if updated_dt is not None else None

    if spec is None:
        return {
            "kind": "custom",
            "readonly": False,
            "market": None,
            "marketLabel": None,
            "updatedAt": updated_iso,
            "scheduleLabel": None,
            "nextRebalanceDate": None,
            "updateRecommended": False,
            "updateReason": "",
        }

    ref_now = now.astimezone(timezone.utc) if now is not None else datetime.now(timezone.utc)
    today = ref_now.date()
    last_rebalance, next_rebalance = get_rebalance_window(spec.schedule_type, today)

    update_recommended = False
    update_reason = ""
    if updated_dt is None:
        update_recommended = True
        update_reason = "缺少更新时间记录，建议刷新成分股"
    elif last_rebalance is not None and updated_dt.date() < last_rebalance:
        update_recommended = True
        update_reason = f"已过 {last_rebalance.isoformat()} 定期调样生效日，建议更新"
    else:
        age_days = (today - updated_dt.date()).days
        if age_days >= spec.max_age_days:
            update_recommended = True
            update_reason = f"距上次更新已超过 {age_days} 天，建议核对刷新"

    return {
        "kind": "index",
        "readonly": True,
        "market": spec.market,
        "marketLabel": spec.market_label,
        "updatedAt": updated_iso,
        "scheduleLabel": spec.schedule_label,
        "nextRebalanceDate": next_rebalance.isoformat() if next_rebalance else None,
        "updateRecommended": update_recommended,
        "updateReason": update_reason,
    }


def _read_codes(filepath: Path) -> set[str]:
    if not filepath.exists():
        return set()
    with open(filepath, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    return {
        str(item.get("code", "")).strip()
        for item in data.get("items", [])
        if isinstance(item, dict) and item.get("code")
    }


def refresh_index_watchlist(filename: str, watchlists_dir: Path) -> Dict[str, Any]:
    """Fetch official constituents for one built-in index and overwrite its YAML."""
    basename = Path(filename).name
    spec = INDEX_CATALOG.get(basename)
    if spec is None:
        raise ValueError(f"Not a built-in index watchlist: {filename}")

    target_path = watchlists_dir / basename
    prev_codes = _read_codes(target_path)

    if spec.market == "CN":
        from quantflow.data.fetch_cn_indices import CN_INDICES, fetch_cn_index

        cfg = CN_INDICES[spec.display_name]
        source = "csindex" if cfg["symbol"].startswith("000") else "sina"
        ok = fetch_cn_index(
            index_name=spec.display_name,
            symbol=cfg["symbol"],
            en_name=cfg["name"],
            filename=basename,
            output_dir=watchlists_dir,
            source=source,
        )
    else:
        from quantflow.data.fetch_indices import INDICES, fetch_and_save

        cfg = INDICES[spec.source_key]
        ok = fetch_and_save(
            spec.source_key,
            cfg["url"],
            cfg["ticker_cols"],
            cfg["name_cols"],
            basename,
            output_dir=watchlists_dir,
        )

    if not ok or not target_path.exists():
        raise RuntimeError(f"Failed to refresh index watchlist: {basename}")

    with open(target_path, "r", encoding="utf-8") as f:
        new_data = yaml.safe_load(f) or {}

    new_codes = _read_codes(target_path)
    meta = build_watchlist_metadata(basename, new_data, target_path)
    return {
        "ok": True,
        "filename": basename,
        "name": new_data.get("name", spec.display_name),
        "itemCount": len(new_data.get("items", [])),
        "previousCount": len(prev_codes),
        "addedCount": len(new_codes - prev_codes),
        "removedCount": len(prev_codes - new_codes),
        "updatedAt": meta["updatedAt"],
        "error": None,
    }


def refresh_all_index_watchlists(watchlists_dir: Path) -> Dict[str, Any]:
    """Refresh all 7 built-in index watchlists, isolating per-index errors."""
    results = []
    succeeded = 0
    failed = 0

    for basename, spec in INDEX_CATALOG.items():
        try:
            res = refresh_index_watchlist(basename, watchlists_dir)
            results.append(res)
            succeeded += 1
        except Exception as exc:
            failed += 1
            results.append(
                {
                    "ok": False,
                    "filename": basename,
                    "name": spec.display_name,
                    "itemCount": 0,
                    "previousCount": len(_read_codes(watchlists_dir / basename)),
                    "addedCount": 0,
                    "removedCount": 0,
                    "updatedAt": None,
                    "error": str(exc),
                }
            )

    return {
        "success": failed == 0,
        "total": len(results),
        "succeeded": succeeded,
        "failed": failed,
        "results": results,
    }
