"""Tests for index catalog, rebalancing schedule freshness, and refresh helpers."""

from datetime import date, datetime, timezone
from unittest.mock import patch

import pytest
import yaml

from quantflow.data.index_catalog import (
    INDEX_CATALOG,
    build_watchlist_metadata,
    get_rebalance_window,
    is_index_watchlist,
    refresh_all_index_watchlists,
    refresh_index_watchlist,
)


class TestIndexCatalogAndSchedules:
    def test_catalog_contains_all_seven_indices(self):
        assert set(INDEX_CATALOG.keys()) == {
            "hushen_300.yaml",
            "zhongzheng_500.yaml",
            "zhongzheng_1000.yaml",
            "chuangyeban.yaml",
            "sp_500.yaml",
            "nasdaq_100.yaml",
            "djia.yaml",
        }
        assert is_index_watchlist("hushen_300.yaml") is True
        assert is_index_watchlist("personal_focus_us.yaml") is False

    def test_cn_semiannual_rebalance_freshness(self):
        # In 2026: June 2nd Fri is Jun 12 -> Mon Jun 15; Dec 2nd Fri is Dec 11 -> Mon Dec 14
        last_d, next_d = get_rebalance_window("cn_semiannual", date(2026, 12, 10))
        assert last_d == date(2026, 6, 15)
        assert next_d == date(2026, 12, 14)

        fresh = build_watchlist_metadata(
            "hushen_300.yaml",
            {"updated_at": "2026-12-10T08:00:00Z"},
            now=datetime(2026, 12, 10, 10, 0, tzinfo=timezone.utc),
        )
        assert fresh["kind"] == "index"
        assert fresh["readonly"] is True
        assert fresh["updateRecommended"] is False
        assert fresh["nextRebalanceDate"] == "2026-12-14"

        stale = build_watchlist_metadata(
            "hushen_300.yaml",
            {"updated_at": "2026-06-01T08:00:00Z"},
            now=datetime(2026, 12, 10, 10, 0, tzinfo=timezone.utc),
        )
        assert stale["updateRecommended"] is True
        assert "2026-06-15" in stale["updateReason"]

    def test_us_quarterly_annual_and_adhoc_schedules(self):
        # S&P 500 Sep 2026: Sep 18 (3rd Fri) + 3 = Sep 21
        last_sp, next_sp = get_rebalance_window("us_quarterly", date(2026, 12, 10))
        assert last_sp == date(2026, 9, 21)
        assert next_sp == date(2026, 12, 21)

        # Nasdaq 100 Dec 2025: Dec 19 (3rd Fri) + 3 = Dec 22; Dec 2026: Dec 21
        last_nq, next_nq = get_rebalance_window("us_annual_dec", date(2026, 12, 10))
        assert last_nq == date(2025, 12, 22)
        assert next_nq == date(2026, 12, 21)

        # DJIA uses max_age_days=90 fallback
        djia_stale = build_watchlist_metadata(
            "djia.yaml",
            {"updated_at": "2026-08-01T00:00:00Z"},
            now=datetime(2026, 12, 10, 0, 0, tzinfo=timezone.utc),
        )
        assert djia_stale["updateRecommended"] is True
        assert "90" in djia_stale["updateReason"] or "超过" in djia_stale["updateReason"]

    def test_custom_watchlist_metadata_and_missing_timestamp(self):
        custom = build_watchlist_metadata("my_picks.yaml", {})
        assert custom["kind"] == "custom"
        assert custom["readonly"] is False
        assert custom["updateRecommended"] is False

        no_ts = build_watchlist_metadata("djia.yaml", {}, filepath=None)
        assert no_ts["updateRecommended"] is True
        assert no_ts["updatedAt"] is None


class TestIndexWatchlistRefresh:
    def test_refresh_single_computes_added_and_removed_counts(self, tmp_path):
        wl_path = tmp_path / "hushen_300.yaml"
        wl_path.write_text(
            yaml.dump(
                {
                    "name": "沪深300_Components",
                    "description": "old",
                    "items": [
                        {"code": "600519.SH", "name": "贵州茅台", "tags": ["沪深300"]},
                        {"code": "000001.SZ", "name": "平安银行", "tags": ["沪深300"]},
                    ],
                },
                sort_keys=False,
                allow_unicode=True,
            ),
            encoding="utf-8",
        )

        def fake_fetch_cn(index_name, symbol, en_name, filename, output_dir=None, source="sina"):
            (output_dir / filename).write_text(
                yaml.dump(
                    {
                        "name": f"{index_name}_Components",
                        "description": "new",
                        "updated_at": "2026-12-10T09:00:00Z",
                        "items": [
                            {"code": "600519.SH", "name": "贵州茅台", "tags": [index_name]},
                            {"code": "300750.SZ", "name": "宁德时代", "tags": [index_name]},
                            {"code": "601318.SH", "name": "中国平安", "tags": [index_name]},
                        ],
                    },
                    sort_keys=False,
                    allow_unicode=True,
                ),
                encoding="utf-8",
            )
            return True

        with patch("quantflow.data.fetch_cn_indices.fetch_cn_index", side_effect=fake_fetch_cn):
            res = refresh_index_watchlist("hushen_300.yaml", tmp_path)

        assert res["ok"] is True
        assert res["itemCount"] == 3
        assert res["previousCount"] == 2
        assert res["addedCount"] == 2
        assert res["removedCount"] == 1
        assert res["updatedAt"] == "2026-12-10T09:00:00Z"

    def test_refresh_single_rejects_custom_filename(self, tmp_path):
        with pytest.raises(ValueError):
            refresh_index_watchlist("personal.yaml", tmp_path)

    def test_refresh_all_isolates_single_source_failure(self, tmp_path):
        def fake_cn(index_name, symbol, en_name, filename, output_dir=None, source="sina"):
            if filename == "zhongzheng_500.yaml":
                return False
            (output_dir / filename).write_text(
                yaml.dump(
                    {
                        "name": f"{index_name}_Components",
                        "updated_at": "2026-12-10T09:00:00Z",
                        "items": [{"code": "600000.SH", "name": "浦发银行", "tags": [index_name]}],
                    },
                    sort_keys=False,
                    allow_unicode=True,
                ),
                encoding="utf-8",
            )
            return True

        def fake_us(name, url, ticker_cols, name_cols, filename, output_dir=None):
            (output_dir / filename).write_text(
                yaml.dump(
                    {
                        "name": f"{name}_Components",
                        "updated_at": "2026-12-10T09:00:00Z",
                        "items": [{"code": "AAPL.US", "name": "Apple", "tags": [name]}],
                    },
                    sort_keys=False,
                    allow_unicode=True,
                ),
                encoding="utf-8",
            )
            return True

        with (
            patch("quantflow.data.fetch_cn_indices.fetch_cn_index", side_effect=fake_cn),
            patch("quantflow.data.fetch_indices.fetch_and_save", side_effect=fake_us),
        ):
            summary = refresh_all_index_watchlists(tmp_path)

        assert summary["total"] == 7
        assert summary["succeeded"] == 6
        assert summary["failed"] == 1
        assert summary["success"] is False
        failed_item = next(r for r in summary["results"] if r["filename"] == "zhongzheng_500.yaml")
        assert failed_item["ok"] is False
