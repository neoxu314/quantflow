"""KDJ Dead Cross sell strategy."""

import pandas as pd
from typing import List

from quantflow.strategies.base import SellStrategy, Condition
from quantflow.indicators.base import IndicatorBase
from quantflow.indicators.factory import IndicatorFactory


class KDJDeadCrossSell(SellStrategy):
    """
    策略定义：KDJ 死叉卖出策略 (KDJ Dead Cross Sell)

    卖出逻辑（需同时满足）：
    1) KDJ 死叉：K 线从上方向下穿越 D 线。
       即：当前 K < D 且上一根 K >= 上一根 D。
       意义：短期动量转弱，KDJ 指标发出卖出信号。
    """

    previous_bars = 1

    @property
    def name(self) -> str:
        return "KDJ_DeadCross"
    
    def get_conditions(self) -> List[Condition]:
        return [
            Condition(field="K", operator="cross_down", value="D"),
        ]
    
    def get_required_indicators(self) -> List[IndicatorBase]:
        return [IndicatorFactory.create("KDJ")]
    
    def generate_signals(self, df: pd.DataFrame) -> pd.DataFrame:
        df = df.copy()
        
        df["kdj_dead_cross_sell"] = (df["K"] < df["D"]) & (df["K"].shift(1) >= df["D"].shift(1))
        
        df["sell_signal"] = df["kdj_dead_cross_sell"]
        df["signal_reason"] = df.apply(
            lambda row: "KDJ dead cross" if row["kdj_dead_cross_sell"] else "",
            axis=1
        )
        
        return df

    def get_diagnostic_steps(self, df: pd.DataFrame) -> List[dict]:
        if df.empty:
            return []
        if "K" not in df.columns or "D" not in df.columns:
            df = IndicatorFactory.create("KDJ").calculate(df)
        curr = df.iloc[-1]
        k_val, d_val = curr.get("K"), curr.get("D")
        k_below = bool(pd.notna(k_val) and pd.notna(d_val) and k_val < d_val)
        if len(df) >= 2:
            prev = df.iloc[-2]
            pk, pd_ = prev.get("K"), prev.get("D")
            prev_ge = bool(pd.notna(pk) and pd.notna(pd_) and pk >= pd_)
            prev_detail = (
                f"prev_K={pk:.1f}, prev_D={pd_:.1f}"
                if pd.notna(pk) and pd.notna(pd_)
                else "prev=-"
            )
        else:
            prev_ge = False
            prev_detail = "insufficient_bars"
        curr_detail = (
            f"K={k_val:.1f}, D={d_val:.1f}" if pd.notna(k_val) and pd.notna(d_val) else "K/D=-"
        )
        return [
            {
                "id": "k_below_d",
                "label": "当日 K < D",
                "passed": k_below,
                "detail": curr_detail,
            },
            {
                "id": "prev_k_ge_d",
                "label": "前日 K ≥ D (死叉穿越)",
                "passed": prev_ge,
                "detail": prev_detail,
            },
        ]
