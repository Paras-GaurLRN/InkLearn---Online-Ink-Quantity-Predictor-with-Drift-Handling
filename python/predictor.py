"""Load the River model, predict production, and learn from delayed feedback.

Integration pattern:
  1. Call predict(record) and store its result with the input row in Oracle.
  2. When actual production becomes known, call observe(record, actual_produce,
     prediction=the_prediction_stored_in_Oracle).
  3. observe() monitors normalized prediction error, updates the model online,
     and rebuilds the model on a bounded recent window if error drift is flagged.
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from model_core import (
    DEFAULT_MODEL_PATH,
    FEATURE_COLUMNS,
    displayable_production,
    load_artifact,
    make_error_detector,
    make_model,
    save_artifact,
    validate_features,
    validate_target,
)

MIN_EXAMPLES_FOR_RETRAIN = 20


class ProductionModelService:
    """Small integration-facing service; database operations stay outside Python."""

    def __init__(self, model_path: str | Path = DEFAULT_MODEL_PATH) -> None:
        self.model_path = Path(model_path).resolve()
        self.artifact = load_artifact(self.model_path)

    def _update_context_drift(self, x: Mapping[str, Any]) -> list[str]:
        """Use one ADWIN detector per feature on training-baseline z-scores."""
        baselines = self.artifact.get("feature_baselines", {})
        detectors = self.artifact.setdefault(
            "feature_detectors", {name: make_error_detector() for name in FEATURE_COLUMNS}
        )
        detected_features: list[str] = []
        for name in FEATURE_COLUMNS:
            value = float(bool(x[name])) if isinstance(x[name], bool) else float(x[name])
            baseline = baselines.get(name, {"mean": 0.0, "std": 1.0})
            standard_deviation = max(float(baseline.get("std", 1.0)), 1e-12)
            z_score = (value - float(baseline.get("mean", 0.0))) / standard_deviation
            # Keep detector input bounded and comparable across differently scaled features.
            z_score = max(-5.0, min(5.0, z_score))
            if name not in detectors:
                detectors[name] = make_error_detector()
            detector = detectors[name]
            detector.update(z_score)
            if detector.drift_detected:
                detected_features.append(name)

        if detected_features:
            self.artifact["context_drift_events"] = int(self.artifact.get("context_drift_events", 0)) + 1
            self.artifact["last_context_drift_at"] = datetime.now(timezone.utc).isoformat()
            self.artifact["last_context_drift_features"] = detected_features
            if not self.artifact.get("context_drift_pending", False):
                self.artifact["context_drift_pending"] = True
                self.artifact["context_drift_feedback_count"] = 0
        return detected_features

    def predict(self, record: Mapping[str, Any]) -> dict[str, Any]:
        """Predict next-day production and monitor incoming feature distributions.

        The online model weights are not trained here because the true label is
        unknown, but input-shift detectors are updated and saved for each record.
        """
        x = validate_features(record)
        context_drift_features = self._update_context_drift(x)
        raw = self.artifact["model"].predict_one(x)
        prediction = displayable_production(raw)
        save_artifact(self.artifact, self.model_path)
        return {
            "prediction": prediction,
            "raw_prediction": None if raw is None else float(raw),
            "target": "produce",
            "model_version": int(self.artifact.get("model_version", 1)),
            "trained_examples": int(self.artifact.get("trained_examples", 0)),
            "context_drift_detected": bool(context_drift_features),
            "context_drift_features": context_drift_features,
            "context_drift_events": int(self.artifact.get("context_drift_events", 0)),
            "prediction_time_utc": datetime.now(timezone.utc).isoformat(),
            "note": "Prediction only; call observe() once the actual next-day production is known.",
        }

    def observe(
        self,
        record: Mapping[str, Any],
        actual_produce: Any,
        prediction: Any | None = None,
    ) -> dict[str, Any]:
        """Apply one labelled example, monitor error drift, optionally retrain recent data.

        Context/input drift is monitored by predict(); this method monitors changes in
        model error and reacts to error-drift alarms when enough recent labels exist.
        Pass the original stored prediction when available. If prediction is omitted,
        the current model is evaluated before it learns this labelled example.
        """
        x = validate_features(record)
        actual = validate_target(actual_produce)

        if prediction is None:
            raw_before_learning = self.artifact["model"].predict_one(x)
            served_prediction = displayable_production(raw_before_learning)
        else:
            served_prediction = validate_target(prediction)

        absolute_error = abs(served_prediction - actual)
        # ADWIN works on a bounded stream here: relative absolute error is clipped to [0, 1].
        normalized_error = min(absolute_error / max(float(actual), 10.0), 1.0)
        detector = self.artifact.get("error_detector") or make_error_detector()
        detector.update(normalized_error)
        drift_detected = bool(detector.drift_detected)

        # Online learning: exactly one labelled instance per call.
        self.artifact["model"].learn_one(x, actual)
        examples = list(self.artifact.get("recent_examples", []))
        examples.append({"x": x, "y": actual})
        examples = examples[-int(self.artifact.get("recent_buffer_size", 200)):]
        self.artifact["recent_examples"] = examples

        errors = list(self.artifact.get("recent_errors", []))
        errors.append(float(absolute_error))
        errors = errors[-int(self.artifact.get("recent_buffer_size", 200)):]
        self.artifact["recent_errors"] = errors

        self.artifact["trained_examples"] = int(self.artifact.get("trained_examples", 0)) + 1
        self.artifact["feedback_count"] = int(self.artifact.get("feedback_count", 0)) + 1
        self.artifact["error_detector"] = detector
        self.artifact["last_feedback_at"] = datetime.now(timezone.utc).isoformat()

        context_drift_pending = bool(self.artifact.get("context_drift_pending", False))
        context_feedback_count = int(self.artifact.get("context_drift_feedback_count", 0))
        if context_drift_pending:
            context_feedback_count += 1
            self.artifact["context_drift_feedback_count"] = context_feedback_count

        retrained = False
        retraining_cause = None
        context_retrain_due = context_drift_pending and context_feedback_count >= MIN_EXAMPLES_FOR_RETRAIN
        if (drift_detected or context_retrain_due) and len(examples) >= MIN_EXAMPLES_FOR_RETRAIN:
            # The adaptive tree also has its own internal alternatives. This explicit
            # rolling-window rebuild is an additional, visible demonstration mechanism.
            recent_model = make_model()
            for example in examples:
                recent_model.learn_one(example["x"], example["y"])
            self.artifact["model"] = recent_model
            self.artifact["error_detector"] = make_error_detector()
            self.artifact["model_version"] = int(self.artifact.get("model_version", 1)) + 1
            self.artifact["last_retrained_at"] = datetime.now(timezone.utc).isoformat()
            self.artifact["context_drift_pending"] = False
            self.artifact["context_drift_feedback_count"] = 0
            retrained = True
            retraining_cause = "context drift" if context_retrain_due else "prediction error drift"

        save_artifact(self.artifact, self.model_path)
        rolling_mae = sum(errors) / len(errors) if errors else None
        rolling_rmse = (sum(error * error for error in errors) / len(errors)) ** 0.5 if errors else None
        return {
            "actual_produce": actual,
            "prediction_used_for_error": served_prediction,
            "absolute_error": absolute_error,
            "rolling_mae": None if rolling_mae is None else round(rolling_mae, 4),
            "rolling_rmse": None if rolling_rmse is None else round(rolling_rmse, 4),
            "normalized_error": round(normalized_error, 6),
            "drift_detected": drift_detected,
            "error_drift_detected": drift_detected,
            "context_retrain_pending": bool(self.artifact.get("context_drift_pending", False)),
            "context_retrain_feedback_count": int(self.artifact.get("context_drift_feedback_count", 0)),
            "context_drift_events": int(self.artifact.get("context_drift_events", 0)),
            "retrained_on_recent_window": retrained,
            "retraining_cause": retraining_cause,
            "recent_window_examples": len(examples),
            "trained_examples": int(self.artifact["trained_examples"]),
            "model_version": int(self.artifact.get("model_version", 1)),
            "checkpoint_saved": str(self.model_path),
        }

    def monitor_labeled_record(
        self,
        record: Mapping[str, Any],
        actual_produce: Any,
        prediction: Any | None = None,
    ) -> dict[str, Any]:
        """Update drift detectors for a known label without changing model weights."""
        x = validate_features(record)
        actual = validate_target(actual_produce)
        monitor_path = self.model_path.with_name("drift_monitor.pkl")
        if monitor_path.exists():
            monitor = load_artifact(monitor_path)
        else:
            monitor = {
                "model": None,
                "error_detector": make_error_detector(),
                "feature_detectors": {
                    name: make_error_detector() for name in FEATURE_COLUMNS
                },
                "context_drift_events": 0,
                "context_retrain_pending": False,
                "context_feedback_count": 0,
                "feature_baselines": self.artifact.get("feature_baselines", {}),
            }

        context_drift_features: list[str] = []
        detectors = monitor["feature_detectors"]
        baselines = monitor.get("feature_baselines", {})
        for name in FEATURE_COLUMNS:
            value = float(bool(x[name])) if isinstance(x[name], bool) else float(x[name])
            baseline = baselines.get(name, {"mean": 0.0, "std": 1.0})
            standard_deviation = max(float(baseline.get("std", 1.0)), 1e-12)
            z_score = (value - float(baseline.get("mean", 0.0))) / standard_deviation
            z_score = max(-5.0, min(5.0, z_score))
            detectors[name].update(z_score)
            if detectors[name].drift_detected:
                context_drift_features.append(name)

        if prediction is None:
            raw_prediction = self.artifact["model"].predict_one(x)
            served_prediction = displayable_production(raw_prediction)
        else:
            served_prediction = validate_target(prediction)

        absolute_error = abs(served_prediction - actual)
        normalized_error = min(absolute_error / max(float(actual), 10.0), 1.0)
        detector = monitor["error_detector"]
        detector.update(normalized_error)
        error_drift_detected = bool(detector.drift_detected)
        monitor["error_detector"] = detector
        if context_drift_features:
            monitor["context_drift_events"] = int(monitor.get("context_drift_events", 0)) + 1
            monitor["last_context_drift_at"] = datetime.now(timezone.utc).isoformat()
            monitor["last_context_drift_features"] = context_drift_features
            if not monitor.get("context_retrain_pending", False):
                monitor["context_retrain_pending"] = True
                monitor["context_feedback_count"] = 0
        if monitor.get("context_retrain_pending", False):
            monitor["context_feedback_count"] = int(monitor.get("context_feedback_count", 0)) + 1
        context_retrain_due = (
            bool(monitor.get("context_retrain_pending", False))
            and int(monitor.get("context_feedback_count", 0)) >= MIN_EXAMPLES_FOR_RETRAIN
        )
        if context_retrain_due:
            monitor["context_retrain_pending"] = False
            monitor["context_feedback_count"] = 0
        save_artifact(monitor, monitor_path)
        return {
            "context_drift_detected": bool(context_drift_features),
            "context_drift_features": context_drift_features,
            "context_retrain_pending": bool(monitor.get("context_retrain_pending", False)),
            "context_retrain_feedback_count": int(monitor.get("context_feedback_count", 0)),
            "context_retrain_due": context_retrain_due,
            "error_drift_detected": error_drift_detected,
            "prediction": served_prediction,
            "actual_produce": actual,
            "absolute_error": absolute_error,
            "model_version": int(self.artifact.get("model_version", 1)),
        }


def _load_json_object(raw: str) -> dict[str, Any]:
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise SystemExit(f"Invalid JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise SystemExit("--features must be a JSON object.")
    return value


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, default=DEFAULT_MODEL_PATH, help="Model checkpoint path.")
    subparsers = parser.add_subparsers(dest="command", required=True)

    predict_parser = subparsers.add_parser("predict", help="Predict next-day production.")
    predict_parser.add_argument("--features", required=True, help="JSON object with the five model features.")

    observe_parser = subparsers.add_parser("observe", help="Learn from a known actual production value.")
    observe_parser.add_argument("--features", required=True, help="JSON object with the five model features.")
    observe_parser.add_argument("--actual", required=True, type=float, help="Actual next-day production.")
    observe_parser.add_argument(
        "--prediction", type=float, default=None,
        help="Original prediction stored with this sample; recommended for valid error tracking.",
    )

    args = parser.parse_args()
    service = ProductionModelService(args.model)
    record = _load_json_object(args.features)

    if args.command == "predict":
        result = service.predict(record)
    else:
        result = service.observe(record, args.actual, prediction=args.prediction)
    print(json.dumps(result, indent=2, default=str))


if __name__ == "__main__":
    main()
