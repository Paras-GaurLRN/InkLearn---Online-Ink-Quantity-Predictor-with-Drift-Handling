"""Incrementally train and save the INKLearn River regression model."""

from __future__ import annotations

import argparse
import csv
from collections import deque
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from model_core import (
    DEFAULT_MODEL_PATH,
    FEATURE_COLUMNS,
    compute_feature_baselines,
    TARGET_COLUMN,
    load_artifact,
    make_error_detector,
    make_model,
    save_artifact,
    validate_features,
    validate_target,
)
from plot_production import DEFAULT_OUTPUT as DEFAULT_PLOT_PATH
from plot_production import save_production_plot

ROOT = Path(__file__).resolve().parent
DEFAULT_DATA_PATH = ROOT / "data" / "ink_production_data.csv"
RECENT_BUFFER_SIZE = 40


def read_training_rows(path: Path) -> list[tuple[dict[str, Any], int]]:
    if not path.exists():
        raise FileNotFoundError(f"Training CSV not found: {path}")
    rows: list[tuple[dict[str, Any], int]] = []
    previous_date: date | None = None
    with path.open("r", newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        required = {"data_date", *FEATURE_COLUMNS, TARGET_COLUMN}
        if len(reader.fieldnames or []) != len(set(reader.fieldnames or [])):
            raise ValueError("Training CSV contains duplicate column names.")
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"Training CSV is missing column(s): {', '.join(sorted(missing))}")
        previous_row: dict[str, Any] | None = None
        for line_number, record in enumerate(reader, start=2):
            try:
                if None in record:
                    raise ValueError("row has more values than the CSV header.")
                missing_values = [
                    column
                    for column in required
                    if record.get(column) is None or record[column].strip() == ""
                ]
                if missing_values:
                    raise ValueError(f"missing value(s): {', '.join(sorted(missing_values))}")
                current_date = date.fromisoformat(record["data_date"])
                if current_date.isoformat() != record["data_date"]:
                    raise ValueError("date must use YYYY-MM-DD format")
                if previous_date is not None and current_date <= previous_date:
                    raise ValueError("dates must be strictly increasing; keep the stream in chronological order")
                x = validate_features(record)
                y = validate_target(record[TARGET_COLUMN])
                if previous_row is not None and previous_date is not None and (current_date - previous_date).days == 1:
                    expected = previous_row["produce"] + previous_row["left"]
                    if int(record["sold"]) + int(record["left"]) != expected:
                        raise ValueError(
                            "daily inventory balance failed: today's sold + left must equal "
                            "yesterday's produce + left."
                        )
                previous_row = {
                    "produce": y,
                    "left": int(record["left"]),
                }
                previous_date = current_date
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Invalid training record on CSV line {line_number}: {exc}") from exc
            rows.append((x, y))
    if not rows:
        raise ValueError("Training CSV contains no data rows.")
    return rows


def build_artifact(
    rows: list[tuple[dict[str, Any], int]],
    source: str,
    model_version: int = 1,
) -> dict[str, Any]:
    if not rows:
        raise ValueError("Cannot train a baseline model without records.")
    model = make_model()
    recent_examples: deque[dict[str, Any]] = deque(maxlen=RECENT_BUFFER_SIZE)
    recent_errors: deque[float] = deque(maxlen=RECENT_BUFFER_SIZE)
    absolute_errors: list[float] = []

    # River learns one record at a time, respecting the date/order of the stream.
    for x, y in rows:
        prediction_before_learning = model.predict_one(x)
        if prediction_before_learning is not None:
            error = abs(float(prediction_before_learning) - y)
            absolute_errors.append(error)
            recent_errors.append(error)
        model.learn_one(x, y)
        recent_examples.append({"x": x, "y": y})

    artifact = {
        "model": model,
        "error_detector": make_error_detector(),
        "feature_detectors": {name: make_error_detector() for name in FEATURE_COLUMNS},
        "feature_baselines": compute_feature_baselines(rows),
        "context_drift_events": 0,
        "recent_examples": list(recent_examples),
        "recent_errors": list(recent_errors),
        "trained_examples": len(rows),
        "model_version": model_version,
        "features": list(FEATURE_COLUMNS),
        "target": TARGET_COLUMN,
        "last_trained_at": datetime.now(timezone.utc).isoformat(),
        "recent_buffer_size": RECENT_BUFFER_SIZE,
        "last_training_data": source,
    }
    return artifact


def train(data_path: Path, model_path: Path) -> dict[str, Any]:
    rows = read_training_rows(data_path)
    artifact = build_artifact(rows, str(data_path.resolve()))
    saved_to = save_artifact(artifact, model_path)
    save_production_plot(
        [None] * min(20, len(rows)),
        output_path=DEFAULT_PLOT_PATH,
        title="Recent production · initial training data",
        actual_values=[target for _, target in rows[-20:]],
    )

    print(f"Model trained incrementally on {len(rows):,} ordered examples.")
    print(f"Model checkpoint saved to: {saved_to}")
    print("Note: this is a synthetic-data demonstration, not a validated production forecast.")
    return artifact


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA_PATH, help="Chronological training CSV path.")
    parser.add_argument("--model", type=Path, default=DEFAULT_MODEL_PATH, help="Output pickle checkpoint path.")
    args = parser.parse_args()
    train(args.data, args.model)


if __name__ == "__main__":
    main()
