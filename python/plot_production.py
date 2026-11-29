"""Plot the newest 20 ordered production values to a PNG for the INKLearn UI."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Iterable

import matplotlib
matplotlib.use("Agg")  # Safe for a PHP/Apache server without a display.
import matplotlib.pyplot as plt
from matplotlib.ticker import MaxNLocator

ROOT = Path(__file__).resolve().parent
DEFAULT_OUTPUT = ROOT.parent / "plot" / "production_plot.png"


def save_production_plot(
    values: Iterable[float | None],
    output_path: str | Path = DEFAULT_OUTPUT,
    title: str = "Last 20 Production Values",
    actual_values: Iterable[float | None] | None = None,
) -> Path:
    """Save a line plot for the last 20 chronological predictions and outcomes.

    Missing predictions/outcomes are represented by None. Numeric-only input
    remains supported for the supplied CLI utility.
    """
    def clean_series(series: Iterable[float | None], name: str) -> list[float | None]:
        cleaned: list[float | None] = []
        for index, value in enumerate(series):
            if value is None:
                cleaned.append(None)
                continue
            try:
                number = float(value)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{name} value at position {index} is not numeric.") from exc
            if not math.isfinite(number):
                raise ValueError(f"{name} value at position {index} is not finite.")
            if number < 0:
                raise ValueError(f"{name} value at position {index} is negative.")
            cleaned.append(number)
        return cleaned

    predictions = clean_series(values, "Prediction")
    actuals = clean_series(actual_values, "Actual") if actual_values is not None else None
    if actuals is not None and len(actuals) != len(predictions):
        raise ValueError("Prediction and actual series must have the same number of values.")
    predictions = predictions[-20:]
    if actuals is not None:
        actuals = actuals[-20:]
    recent = predictions if actuals is None else [*predictions, *actuals]
    destination = Path(output_path).resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)

    fig, ax = plt.subplots(figsize=(9.5, 4.6), dpi=150)
    if not any(value is not None for value in recent):
        ax.text(0.5, 0.5, "No production values available yet", ha="center", va="center", transform=ax.transAxes)
        ax.set_xticks([])
        ax.set_yticks([])
    else:
        x_values = list(range(1, len(predictions) + 1))
        if any(value is not None for value in predictions):
            ax.plot(
                x_values,
                predictions,
                marker="o",
                linewidth=2,
                markersize=4,
                label="Production" if actuals is None else "Predicted",
            )
        if actuals is not None and any(value is not None for value in actuals):
            ax.plot(x_values, actuals, marker="o", linewidth=2, markersize=4, label="Actual")
        ax.set_xlabel("Production day (chronological order)")
        ax.set_ylabel("Production units")
        ax.grid(True, alpha=0.25)
        if len(x_values) > 1:
            ax.set_xlim(x_values[0], x_values[-1])
        ax.xaxis.set_major_locator(MaxNLocator(integer=True, nbins=8))
        if actuals is not None:
            ax.legend(frameon=False)
    ax.set_title(title)
    fig.tight_layout()
    fig.savefig(destination, format="png", bbox_inches="tight")
    plt.close(fig)
    return destination


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--values-json", help="JSON array of ordered production values.")
    parser.add_argument("--input-json", type=Path, help="File containing a JSON array of ordered production values.")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="Output PNG path.")
    parser.add_argument("--title", default="Last 20 Production Values", help="Plot title.")
    args = parser.parse_args()

    if args.values_json is None and args.input_json is None:
        parser.error("Provide --values-json or --input-json.")
    if args.values_json is not None and args.input_json is not None:
        parser.error("Use either --values-json or --input-json, not both.")

    if args.values_json is not None:
        try:
            values = json.loads(args.values_json)
        except json.JSONDecodeError as exc:
            parser.error(f"Invalid JSON array: {exc}")
    else:
        try:
            values = json.loads(args.input_json.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            parser.error(f"Could not read JSON values: {exc}")

    if not isinstance(values, list):
        parser.error("The JSON input must be an array of numeric production values.")
    path = save_production_plot(values, args.output, args.title)
    print(f"Saved plot to: {path}")


if __name__ == "__main__":
    main()
