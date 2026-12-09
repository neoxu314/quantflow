"""Tests for BaoStock adapter."""

from unittest.mock import Mock

import baostock.common.context as bs_context
import pytest

from quantflow.data.adapters import baostock as baostock_module
from quantflow.data.adapters.baostock import BaoStockDataSource
from quantflow.data.base import StockCode

_FIELDS = ["date", "code", "open", "high", "low", "close", "volume", "amount"]


class _FakeReply:
    def __init__(self, fields=None, rows=None, *, error_code="0", error_msg="", fail_after=None):
        self.fields = fields or []
        self._rows = list(rows or [])
        self._idx = 0
        self.error_code = error_code
        self.error_msg = error_msg
        self._fail_after = fail_after
        self._current = None

    def next(self):
        if self._fail_after is not None and self._idx >= self._fail_after[0]:
            self.error_code, self.error_msg = self._fail_after[1]
            return False
        if self._idx >= len(self._rows):
            return False
        self._current = self._rows[self._idx]
        self._idx += 1
        return True

    def get_row_data(self):
        return self._current


def _ok_kline_reply(code="sh.600000", close="10.0"):
    return _FakeReply(
        _FIELDS,
        [["2026-12-08", code, close, close, close, close, "1000", "10000"]],
    )


def _ok_anchor_reply(close="10.0"):
    return _FakeReply(["date", "close"], [["2026-12-08", close]])


@pytest.fixture
def baostock_source():
    return BaoStockDataSource(adjust="qfq")


@pytest.fixture
def no_sleep(monkeypatch):
    sleep_mock = Mock()
    monkeypatch.setattr(baostock_module, "cancellable_sleep", sleep_mock)
    return sleep_mock


class TestBaoStockDataSource:
    def test_supports_cn_market(self, baostock_source):
        assert baostock_source.supports_market("cn")
        assert baostock_source.supports_market("A股")
        assert not baostock_source.supports_market("us")

    def test_get_name(self, baostock_source):
        assert baostock_source.get_name() == "BaoStock"

    def test_adjust_map(self, baostock_source):
        assert baostock_source.ADJUST_MAP["qfq"] == "2"
        assert baostock_source.ADJUST_MAP["hfq"] == "1"
        assert baostock_source.ADJUST_MAP["none"] == "3"

    def test_main_query_network_error_resets_and_relogins(
        self, baostock_source, monkeypatch, no_sleep
    ):
        dead_sock = Mock()
        monkeypatch.setattr(bs_context, "default_socket", dead_sock, raising=False)

        bs_mock = Mock()
        bs_mock.login.return_value = Mock(error_code="0", error_msg="success")
        bs_mock.query_history_k_data_plus.side_effect = [
            _FakeReply(error_code="10002007", error_msg="网络接收错误。"),
            _ok_kline_reply(),
            _ok_anchor_reply(),
        ]
        baostock_source._bs = bs_mock
        baostock_source._logged_in = True

        df = baostock_source.fetch_ohlcv(StockCode("600000", "SH"), "2026-12-01", "2026-12-08")

        assert len(df) == 1
        assert df["close"].iloc[0] == pytest.approx(10.0)
        dead_sock.close.assert_called_once()
        assert getattr(bs_context, "default_socket", None) is None
        bs_mock.login.assert_called_once()
        assert baostock_source._logged_in is True
        no_sleep.assert_called_once_with(1.0)

    def test_qfq_anchor_network_error_resets_and_relogins(
        self, baostock_source, monkeypatch, no_sleep
    ):
        dead_sock = Mock()
        monkeypatch.setattr(bs_context, "default_socket", dead_sock, raising=False)

        bs_mock = Mock()
        bs_mock.login.return_value = Mock(error_code="0", error_msg="success")
        bs_mock.query_history_k_data_plus.side_effect = [
            _ok_kline_reply("sz.002304", "80.0"),
            _FakeReply(error_code="10002007", error_msg="网络接收错误。"),
            _ok_kline_reply("sz.002304", "80.0"),
            _ok_anchor_reply("80.0"),
        ]
        baostock_source._bs = bs_mock
        baostock_source._logged_in = True

        df = baostock_source.fetch_ohlcv(StockCode("002304", "SZ"), "2026-12-01", "2026-12-08")

        assert len(df) == 1
        assert df["close"].iloc[0] == pytest.approx(80.0)
        dead_sock.close.assert_called_once()
        bs_mock.login.assert_called_once()
        assert baostock_source._logged_in is True

    def test_exhausted_network_retries_do_not_poison_next_stock(
        self, baostock_source, monkeypatch, no_sleep
    ):
        monkeypatch.setattr(bs_context, "default_socket", Mock(), raising=False)

        bs_mock = Mock()
        bs_mock.login.return_value = Mock(error_code="0", error_msg="success")
        net_err = _FakeReply(error_code="10002007", error_msg="网络接收错误。")
        bs_mock.query_history_k_data_plus.side_effect = [
            net_err,
            net_err,
            net_err,
            _ok_kline_reply("sh.600036", "35.0"),
            _ok_anchor_reply("35.0"),
        ]
        baostock_source._bs = bs_mock
        baostock_source._logged_in = True

        with pytest.raises(ConnectionError, match="网络接收错误"):
            baostock_source.fetch_ohlcv(StockCode("002304", "SZ"), "2026-12-01", "2026-12-08")

        assert baostock_source._logged_in is False
        assert bs_mock.login.call_count == 2  # retries 2 & 3 re-logged in

        df = baostock_source.fetch_ohlcv(StockCode("600036", "SH"), "2026-12-01", "2026-12-08")
        assert len(df) == 1
        assert df["close"].iloc[0] == pytest.approx(35.0)
        assert bs_mock.login.call_count == 3  # next stock re-logged in cleanly
        assert baostock_source._logged_in is True

    def test_page_fetch_connection_error_resets_and_relogins(
        self, baostock_source, monkeypatch, no_sleep
    ):
        monkeypatch.setattr(bs_context, "default_socket", Mock(), raising=False)

        bs_mock = Mock()
        bs_mock.login.return_value = Mock(error_code="0", error_msg="success")
        partial_reply = _FakeReply(
            _FIELDS,
            [["2026-12-08", "sh.600000", "10.0", "10.0", "10.0", "10.0", "1000", "10000"]],
            fail_after=(1, ("10002004", "网络接收时连接断开")),
        )
        bs_mock.query_history_k_data_plus.side_effect = [
            partial_reply,
            _ok_kline_reply(),
            _ok_anchor_reply(),
        ]
        baostock_source._bs = bs_mock
        baostock_source._logged_in = True

        df = baostock_source.fetch_ohlcv(StockCode("600000", "SH"), "2026-12-01", "2026-12-08")
        assert len(df) == 1
        bs_mock.login.assert_called_once()

    def test_listing_date_connection_error_resets_session(self, baostock_source, monkeypatch):
        dead_sock = Mock()
        monkeypatch.setattr(bs_context, "default_socket", dead_sock, raising=False)

        bs_mock = Mock()
        bs_mock.query_stock_basic.return_value = _FakeReply(
            error_code="10002007", error_msg="网络接收错误。"
        )
        baostock_source._bs = bs_mock
        baostock_source._logged_in = True

        assert baostock_source._listing_date("sh.600000") is None
        assert baostock_source._logged_in is False
        dead_sock.close.assert_called_once()
        assert getattr(bs_context, "default_socket", None) is None

    def test_non_connection_error_raises_runtime_error_without_logout(
        self, baostock_source, no_sleep
    ):
        bs_mock = Mock()
        bs_mock.query_history_k_data_plus.return_value = _FakeReply(
            error_code="10004011", error_msg="无效的证券代码"
        )
        baostock_source._bs = bs_mock
        baostock_source._logged_in = True

        with pytest.raises(RuntimeError, match="无效的证券代码"):
            baostock_source.fetch_ohlcv(StockCode("600000", "SH"), "2026-12-01", "2026-12-08")

        assert baostock_source._logged_in is True
        bs_mock.login.assert_not_called()

    @pytest.mark.parametrize(
        ("kwargs", "pattern"),
        [
            ({"period": "5m"}, "Unsupported BaoStock period"),
            ({"adjust": "invalid"}, "Invalid adjust"),
        ],
    )
    def test_invalid_inputs_fail_fast_without_retrying(
        self, baostock_source, no_sleep, kwargs, pattern
    ):
        with pytest.raises(ValueError, match=pattern):
            baostock_source.fetch_ohlcv(
                StockCode("600000", "SH"), "2026-12-01", "2026-12-08", **kwargs
            )
        no_sleep.assert_not_called()

    def test_reset_connection_clears_socket_even_when_close_raises(
        self, baostock_source, monkeypatch
    ):
        broken_sock = Mock()
        broken_sock.close.side_effect = OSError("already closed")
        monkeypatch.setattr(bs_context, "default_socket", broken_sock, raising=False)
        baostock_source._logged_in = True

        baostock_source._reset_connection()

        assert baostock_source._logged_in is False
        broken_sock.close.assert_called_once()
        assert getattr(bs_context, "default_socket", None) is None
