"""Strategy Registry."""
from typing import Dict, Type
from quantflow.strategies.base import StrategyBase
from quantflow.strategies.buy import (
    DailyBullishMidRangeBuy,
    DailyBullishOversoldBuy,
    DailyBullishOversoldMacdAtrBuy,
    DailyBullishOversoldMacdAtrCnBuy,
    DailyBullishOversoldMacdBuy,
)
from quantflow.strategies.sell import (
    KDJDeadCrossSell,
    DualLineBearZoneSell,
    MainForceDistributionCnSell,
)

STRATEGY_REGISTRY: Dict[str, Type[StrategyBase]] = {
    "daily_bull_mid_range": DailyBullishMidRangeBuy,
    "daily_bull_oversold": DailyBullishOversoldBuy,
    "daily_bull_oversold_macd": DailyBullishOversoldMacdBuy,
    "daily_bull_oversold_macd_atr": DailyBullishOversoldMacdAtrBuy,
    "daily_bull_oversold_macd_atr_cn": DailyBullishOversoldMacdAtrCnBuy,
    "kdj_dead_cross": KDJDeadCrossSell,
    "dual_line_bear": DualLineBearZoneSell,
    "main_force_distribution_cn": MainForceDistributionCnSell,
}

def get_strategy_class(name: str) -> Type[StrategyBase]:
    if name not in STRATEGY_REGISTRY:
        raise ValueError(f"Unknown strategy '{name}'. Valid: {list(STRATEGY_REGISTRY.keys())}")
    return STRATEGY_REGISTRY[name]
