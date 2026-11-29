"""Generate deterministic, synthetic INKO production data for development/demo use.

The generated data are invented demonstration values, not INKO's real records.
The --drift-after option changes the data-generating regime from a selected row,
which is useful for exercising an online pipeline later.
"""

from __future__ import annotations

import argparse
import csv
import math
import random
from datetime import date, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
DEFAULT_OUTPUT = ROOT / "data" / "ink_production_data.csv"
START_DATE = date(2024, 1, 1)
CSV_COLUMNS = [
    "data_date",
    "price",
    "sold",
    "left",
    "profit",
    "special_occasion",
    "produce",
]

# Approximate dates are used strictly to make the fictional demo more varied.
FIXED_OCCASIONS = {
    "01-01", "02-14", "03-08", "05-01", "08-15", "10-02", "12-25",
    "11-01", "10-20", "11-08",
}


class SyntheticProductionGenerator:
    """Stateful generator that maintains inventory consistency between days."""

    def __init__(self, seed: int = 42, start_date: date = START_DATE) -> None:
        self.rng = random.Random(seed)
        self.start_date = start_date
        self.day_index = 0
        self.previous_left = 25
        self.previous_amount = 68
        self.previous_price = 100.0
        self.previous_profit = 100.0
        self._current_day: dict[str, Any] | None = None

    def _simulate_day(self, drift_enabled: bool) -> dict[str, Any]:
        current_date = self.start_date + timedelta(days=self.day_index)
        month_day = current_date.strftime("%m-%d")
        special = month_day in FIXED_OCCASIONS or self.rng.random() < (0.07 if not drift_enabled else 0.11)

        # A fictional market price random walk with a weak profit signal.
        trend = 0.02 if not drift_enabled else 0.07
        price = max(
            35.0,
            self.previous_price + trend + 0.0008 * self.previous_profit + self.rng.gauss(0, 1.25),
        )

        # The drift regime changes demand level, persistence, price sensitivity,
        # special-occasion effect, and noise. This alters the feature/target context.
        if drift_enabled:
            base_demand = 102.0
            persistence = 0.58
            occasion_effect = 42.0
            price_sensitivity = 0.22
            demand_noise = 12.0
        else:
            base_demand = 68.0
            persistence = 0.34
            occasion_effect = 19.0
            price_sensitivity = 0.75
            demand_noise = 8.0

        weekly_seasonality = 4.0 * math.sin(2.0 * math.pi * self.day_index / 7.0)
        annual_seasonality = 5.0 * math.sin(2.0 * math.pi * self.day_index / 365.25)
        price_change = price - self.previous_price
        demand = (
            base_demand
            + persistence * (self.previous_amount - base_demand)
            + (occasion_effect if special else 0.0)
            + weekly_seasonality
            + annual_seasonality
            - price_sensitivity * price_change
            + self.rng.gauss(0, demand_noise)
        )
        amount = max(1, int(round(demand)))

        # Maintain an intended safety-stock level; the actual leftover always
        # follows the exact inventory identity, even when no production is needed.
        safety_stock = max(
            0,
            int(round(18 + 0.18 * amount + (12 if special else 0) + self.rng.gauss(0, 3.0))),
        )
        left_yesterday = self.previous_left
        production_today = max(0, amount + safety_stock - left_yesterday)
        left = left_yesterday + production_today - amount

        unit_margin = 5.0 + self.rng.gauss(0, 0.35)
        production_cost = 1.25 if not drift_enabled else 1.65
        overhead = 190.0 if not drift_enabled else 235.0
        profit = amount * unit_margin - production_today * production_cost - overhead + self.rng.gauss(0, 80.0)

        row = {
            "data_date": current_date.isoformat(),
            "price": round(price, 2),
            "sold": amount,
            "left": left,
            "profit": round(profit, 2),
            "special_occasion": int(special),
        }

        assert amount + left == production_today + left_yesterday
        assert amount >= 1 and left >= 0 and production_today >= 0

        self.previous_left = left
        self.previous_amount = amount
        self.previous_price = price
        self.previous_profit = profit
        self.day_index += 1
        return row

    def next_record(self, drift_enabled: bool = False) -> dict[str, Any]:
        """Return one feature row labelled with the following day's production.

        Keep a one-day lookahead so successive calls are chronologically adjacent.
        Flipping drift_enabled changes the next simulated day and thereafter.
        """
        if self._current_day is None:
            self._current_day = self._simulate_day(drift_enabled=drift_enabled)
        next_day = self._simulate_day(drift_enabled=drift_enabled)
        output = dict(self._current_day)
        output["produce"] = next_day["production_today"]
        self._current_day = next_day
        return output


def generate_dataset(
    n_rows: int = 1000,
    seed: int = 42,
    output_path: str | Path = DEFAULT_OUTPUT,
    drift_after: int | None = None,
) -> Path:
    if n_rows < 1:
        raise ValueError("n_rows must be at least 1.")
    if drift_after is not None and drift_after < 0:
        raise ValueError("drift_after must be >= 0.")

    generator = SyntheticProductionGenerator(seed=seed)
    rows = []
    for index in range(n_rows):
        drift_enabled = drift_after is not None and index >= drift_after
        rows.append(generator.next_record(drift_enabled=drift_enabled))

    destination = Path(output_path).resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    return destination


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=1000, help="Number of labelled daily rows (default: 1000).")
    parser.add_argument("--seed", type=int, default=42, help="Random seed for reproducibility.")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="Output CSV path.")
    parser.add_argument(
        "--drift-after",
        type=int,
        default=None,
        help="Enable the shifted synthetic regime starting at this zero-based row index.",
    )
    args = parser.parse_args()
    path = generate_dataset(args.rows, args.seed, args.output, args.drift_after)
    print(f"Wrote {args.rows:,} synthetic rows to: {path}")
    if args.drift_after is not None:
        print(f"Synthetic regime shift begins at row index {args.drift_after} (0-based).")
    print("Reminder: these are fictional demo values, not actual company data.")


if __name__ == "__main__":
    main()
