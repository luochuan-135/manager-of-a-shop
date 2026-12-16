"""T14 评测统计工具：二项比例 Wilson 95% 置信区间（纯标准库）。

采用 Wilson score interval，相比正态近似在 n 较小或比例接近 0/1 时更稳健，
适用于 C5 dev/holdout 的小样本比例指标（EA、行为符合率、分项准确率等）。
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from typing import Any

Z_95 = 1.959963984540054

WILSON_METHOD_NOTE = "Wilson score interval, z=1.959964 (95% two-sided)"


def wilson_interval(successes: int, n: int, *, z: float = Z_95) -> dict[str, Any]:
    """返回二项比例 p=successes/n 的 Wilson 置信区间。

    n=0 时各数值字段为 None（不编造区间）；区间始终裁剪到 [0, 1]。
    """
    if n < 0 or successes < 0 or successes > n:
        raise ValueError(f"非法比例计数: successes={successes}, n={n}")
    if n == 0:
        return {
            "k": 0,
            "n": 0,
            "rate": None,
            "ci_low": None,
            "ci_high": None,
            "width": None,
            "width_pp": None,
            "z": round(z, 6),
        }
    p = successes / n
    z2 = z * z
    denom = 1.0 + z2 / n
    center = (p + z2 / (2.0 * n)) / denom
    margin = z * math.sqrt(p * (1.0 - p) / n + z2 / (4.0 * n * n)) / denom
    low = max(0.0, center - margin)
    high = min(1.0, center + margin)
    width = high - low
    return {
        "k": successes,
        "n": n,
        "rate": round(p, 4),
        "ci_low": round(low, 4),
        "ci_high": round(high, 4),
        "width": round(width, 4),
        "width_pp": round(width * 100, 2),
        "z": round(z, 6),
    }


def wilson_from_flags(flags: Iterable[Any]) -> dict[str, Any]:
    """对布尔/可转 bool 的逐项结果计算 Wilson 区间（truthy 记 1）。"""
    values = [1 if flag else 0 for flag in flags]
    return wilson_interval(sum(values), len(values))
