"""A-share main-force distribution sell/alert strategy."""

from typing import List

import pandas as pd

from quantflow.indicators.base import Condition, IndicatorBase
from quantflow.indicators.factory import IndicatorFactory
from quantflow.strategies.base import SellStrategy

_PATTERN_COLUMNS = (
    ("dist_s1", "S1"),
    ("dist_s2", "S2"),
    ("dist_s3", "S3"),
    ("dist_s4", "S4"),
    ("dist_s5", "S5"),
)


class MainForceDistributionCnSell(SellStrategy):
    """【仅限A股】主力出货信号（S1~S5）卖出/风控告警策略。

    适用于 A 股日线级别。当触发 S1（加速后天量大阴）、S2（次高点巨量长阴）、
    S3（新高后阶梯放量下跌）、S4（双头双放量巨阴）或 S5（顶部绿肥红瘦）
    任意主力出货形态时发出卖出告警，并在 signal_reason 中标注命中的形态编号。
    """

    @property
    def name(self) -> str:
        return "MainForceDistributionCN"

    def get_conditions(self) -> List[Condition]:
        return []

    def get_required_indicators(self) -> List[IndicatorBase]:
        return [IndicatorFactory.create("Distribution")]

    def generate_signals(self, df: pd.DataFrame) -> pd.DataFrame:
        required_cols = {"is_distribution_signal", *(col for col, _ in _PATTERN_COLUMNS)}
        if not required_cols.issubset(df.columns):
            df = IndicatorFactory.create("Distribution").calculate(df)

        df = df.copy()
        triggered = df["is_distribution_signal"].fillna(False).astype(bool)
        df["distribution_sell"] = triggered
        df["sell_signal"] = triggered

        def _reason(row: pd.Series) -> str:
            if not row["distribution_sell"]:
                return ""
            tags = [label for col, label in _PATTERN_COLUMNS if bool(row.get(col, False))]
            detail = ", ".join(tags) if tags else "signal"
            return f"[A股] Main-force distribution: {detail}"

        df["signal_reason"] = df.apply(_reason, axis=1)
        return df

    def get_diagnostic_steps(self, df: pd.DataFrame) -> List[dict]:
        if df.empty:
            return []
        required_cols = {"is_distribution_signal", *(col for col, _ in _PATTERN_COLUMNS)}
        if not required_cols.issubset(df.columns):
            df = IndicatorFactory.create("Distribution").calculate(df)
        row = df.iloc[-1]
        triggered = bool(
            pd.notna(row.get("is_distribution_signal"))
            and row.get("is_distribution_signal")
        )
        tags = [
            label
            for col, label in _PATTERN_COLUMNS
            if pd.notna(row.get(col)) and bool(row.get(col))
        ]
        return [
            {
                "id": "is_distribution_signal",
                "label": "主力出货信号 (S1~S5)",
                "passed": triggered,
                "detail": ", ".join(tags) if tags else "none",
            }
        ]
