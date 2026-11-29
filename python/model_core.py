"""Shared model creation, validation, and persistence utilities for INKLearn.

Only the five documented production features are passed to River. The date and
inventory bookkeeping columns are retained in CSV/database records for ordering
and validation, but are deliberately excluded from the model feature dictionary.
"""

from __future__ import annotations

import math
import os
import pickle
import tempfile
from pathlib import Path
from typing import Any, Mapping

ROOT = Path(__file__).resolve().parent
DEFAULT_MODEL_PATH = ROOT / "models" / "ink_production_model.pkl"
FEATURE_COLUMNS = ("price", "sold", "left", "profit", "special_occasion")
TARGET_COLUMN = "produce"


def make_model():
    """Create the specified online scaler + Hoeffding Adaptive Tree Regressor."""
    from river import preprocessing, tree

    return preprocessing.StandardScaler() | tree.HoeffdingAdaptiveTreeRegressor(
        grace_period=30,
        delta=1e-5,
        leaf_prediction="adaptive",
        drift_window_threshold=20,
        seed=42,
    )


def make_error_detector():
    """ADWIN detector over bounded, normalized prediction errors or feature values."""
    from river import drift

    return drift.ADWIN(delta=0.002, grace_period=20)


def compute_feature_baselines(rows) -> dict[str, dict[str, float]]:
    """Calculate training-set means/stds used to scale values for input-drift checks."""
    samples = list(rows)
    if not samples:
        raise ValueError("Cannot compute feature baselines without training examples.")
    baselines: dict[str, dict[str, float]] = {}
    for feature in FEATURE_COLUMNS:
        values = [float(bool(x[feature])) if isinstance(x[feature], bool) else float(x[feature]) for x, _ in samples]
        mean = sum(values) / len(values)
        variance = sum((value - mean) ** 2 for value in values) / len(values)
        std = math.sqrt(variance)
        baselines[feature] = {"mean": mean, "std": std if std > 1e-12 else 1.0}
    return baselines


def _as_finite_number(name: str, value: Any) -> float:
    if isinstance(value, bool):
        raise ValueError(f"'{name}' must be numeric, not a boolean.")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"'{name}' must be numeric.") from exc
    if not math.isfinite(number):
        raise ValueError(f"'{name}' must be finite.")
    return number


def _as_nonnegative_integer(name: str, value: Any, minimum: int = 0) -> int:
    number = _as_finite_number(name, value)
    if number < minimum:
        raise ValueError(f"'{name}' must be >= {minimum}.")
    if not number.is_integer():
        raise ValueError(f"'{name}' must be a whole number of units.")
    return int(number)


def parse_special_occasion(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in {"true", "1", "yes", "y"}:
            return True
        if normalized in {"false", "0", "no", "n"}:
            return False
    raise ValueError("'special_occasion' must be a boolean or 0/1 value.")


def validate_features(record: Mapping[str, Any]) -> dict[str, float | bool]:
    """Return only model features after applying the documented constraints."""
    missing = [column for column in FEATURE_COLUMNS if column not in record]
    if missing:
        raise ValueError(f"Missing required feature(s): {', '.join(missing)}")

    price = _as_finite_number("price", record["price"])
    if price <= 0:
        raise ValueError("'price' must be greater than zero.")

    sold = _as_nonnegative_integer("sold", record["sold"], minimum=1)
    left = _as_nonnegative_integer("left", record["left"], minimum=0)
    profit = _as_finite_number("profit", record["profit"])
    occasion = parse_special_occasion(record["special_occasion"])

    validated: dict[str, float | bool] = {
        "price": price,
        "sold": sold,
        "left": left,
        "profit": profit,
        "special_occasion": occasion,
    }
    return validated


def validate_target(value: Any) -> int:
    """Production is a non-negative whole number of units."""
    return _as_nonnegative_integer(TARGET_COLUMN, value, minimum=1)


def displayable_production(raw_prediction: Any) -> int:
    """Convert a regression output to a feasible production quantity."""
    if raw_prediction is None:
        raise RuntimeError("The model returned no prediction. Train the model first.")
    number = _as_finite_number("prediction", raw_prediction)
    return max(0, int(round(number)))


def save_artifact(artifact: dict[str, Any], path: str | Path = DEFAULT_MODEL_PATH) -> Path:
    """Atomically save a trusted Python pickle checkpoint."""
    destination = Path(path).resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{destination.name}.", suffix=".tmp", dir=destination.parent
    )
    try:
        with os.fdopen(fd, "wb") as stream:
            pickle.dump(artifact, stream, protocol=pickle.HIGHEST_PROTOCOL)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_name, destination)
    except Exception:
        try:
            os.unlink(temporary_name)
        except FileNotFoundError:
            pass
        raise
    return destination


def load_artifact(path: str | Path = DEFAULT_MODEL_PATH) -> dict[str, Any]:
    """Load a checkpoint produced by this project. Never load untrusted pickle files."""
    source = Path(path).resolve()
    if not source.exists():
        raise FileNotFoundError(
            f"Model checkpoint not found at {source}. Run train_model.py first."
        )
    with source.open("rb") as stream:
        artifact = pickle.load(stream)
    if not isinstance(artifact, dict) or "model" not in artifact:
        raise ValueError(f"'{source}' is not a valid INKLearn model checkpoint.")
    return artifact
