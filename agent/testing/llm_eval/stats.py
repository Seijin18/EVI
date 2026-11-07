"""Small-sample statistics for the llm-eval suites (Wilson score interval, 95 %)."""

from __future__ import annotations

import math

SMALL_N = 30
SMALL_N_WARNING = "n pequeno: o intervalo é largo"


def wilson_interval(successes: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """Wilson score interval for a binomial proportion; ``n == 0`` -> (0.0, 1.0)."""
    if n <= 0:
        return 0.0, 1.0
    p = successes / n
    z2 = z * z
    denom = 1 + z2 / n
    centre = (p + z2 / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z2 / (4 * n * n)) / denom
    return max(0.0, centre - half), min(1.0, centre + half)


def format_ci(successes: int, n: int) -> str:
    """``23/25 = 92 % [IC95 75–98 %]``."""
    low, high = wilson_interval(successes, n)
    pct = round(100 * successes / n) if n else 0
    return f"{successes}/{n} = {pct} % [IC95 {round(100 * low)}–{round(100 * high)} %]"


def small_n_warning(n: int) -> str | None:
    return SMALL_N_WARNING if n < SMALL_N else None


def gate_failures(
    successes: int, n: int, accuracy: float, min_accuracy: float, min_lower_bound: float | None,
    what: str = "accuracy",
) -> list[str]:
    """Gate messages (empty = pass). The lower-bound gate is off when ``min_lower_bound`` is None."""
    fails: list[str] = []
    if accuracy < min_accuracy:
        fails.append(f"{what} {accuracy:.0%} < {min_accuracy:.0%}")
    if min_lower_bound is not None:
        low, _ = wilson_interval(successes, n)
        if low < min_lower_bound:
            fails.append(f"{what} lower bound {low:.0%} < {min_lower_bound:.0%}")
    return fails
