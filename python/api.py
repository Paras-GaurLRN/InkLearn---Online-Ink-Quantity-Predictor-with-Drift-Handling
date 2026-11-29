"""JSON stdin/stdout model bridge called by the authenticated PHP API."""

from __future__ import annotations

import csv
import json
import os
import shutil
import sys
import tempfile
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterator, Mapping

from model_core import (
    DEFAULT_MODEL_PATH,
    FEATURE_COLUMNS,
    TARGET_COLUMN,
    load_artifact,
    save_artifact,
    validate_features,
    validate_target,
)
from plot_production import DEFAULT_OUTPUT as DEFAULT_PLOT_PATH
from plot_production import save_production_plot
from predictor import ProductionModelService
from train_model import build_artifact

ROOT = Path(__file__).resolve().parent
DRIFT_DATA_PATH = ROOT / "data" / "ink_production_drift_demo.csv"
STATE_PATH = ROOT / "data" / "runtime_state.json"
LOCK_PATH = ROOT / "data" / ".api.lock"
BASELINE_MODEL_PATH = ROOT / "models" / "ink_production_model_baseline.pkl"
CANDIDATE_MODEL_PATH = ROOT / "models" / "ink_production_model_candidate.pkl"
MONITOR_PATH = ROOT / "models" / "drift_monitor.pkl"
CANDIDATE_PLOT_PATH = ROOT.parent / "plot" / "production_plot_candidate.png"
DRIFT_START_INDEX = 700


@contextmanager
def exclusive_api_lock() -> Iterator[None]:
    """Serialize model checkpoint changes across Apache workers."""
    LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    with LOCK_PATH.open("a+b") as stream:
        if os.name == "nt":
            import msvcrt

            stream.seek(0, os.SEEK_END)
            if stream.tell() == 0:
                stream.write(b"\0")
                stream.flush()
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def _read_drift_csv() -> list[dict[str, str]]:
    if not DRIFT_DATA_PATH.is_file():
        raise FileNotFoundError(f"Drift fixture was not found: {DRIFT_DATA_PATH.name}")
    with DRIFT_DATA_PATH.open("r", newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream)
        if not reader.fieldnames or len(reader.fieldnames) != len(set(reader.fieldnames)):
            raise ValueError("Drift fixture has missing or duplicate column names.")
        expected = {"data_date", *FEATURE_COLUMNS, TARGET_COLUMN}
        missing = expected - set(reader.fieldnames)
        if missing:
            raise ValueError(f"Drift fixture is missing columns: {', '.join(sorted(missing))}")
        return list(reader)


def _drift_cursor() -> int:
    if not STATE_PATH.exists():
        return DRIFT_START_INDEX
    state = json.loads(STATE_PATH.read_text(encoding="utf-8"))
    cursor = state.get("drift_csv_cursor", DRIFT_START_INDEX)
    if not isinstance(cursor, int) or cursor < DRIFT_START_INDEX:
        raise ValueError("The saved drift-demo cursor is invalid.")
    return cursor


def _atomic_json_write(path: Path, value: Mapping[str, Any]) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value), encoding="utf-8")
    os.replace(temporary, path)


def _database_features(row: Mapping[str, Any]) -> dict[str, Any]:
    try:
        occasion_value = int(row["special_occasion"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("special_occasion must be 0 or 1.") from exc
    if occasion_value not in (0, 1):
        raise ValueError("special_occasion must be 0 or 1.")
    return {
        "data_date": str(row["data_date"]),
        "price": row["price"],
        "sold": row["sold"],
        "left": row["left"],
        "profit": row["profit"],
        "special_occasion": occasion_value,
    }


def _build_baseline(rows: list[Mapping[str, Any]]) -> dict[str, Any]:
    if not rows:
        raise ValueError("Oracle record has no baseline rows.")
    examples: list[tuple[dict[str, Any], int]] = []
    previous_date: date | None = None
    previous: Mapping[str, Any] | None = None
    for row in rows:
        features = _database_features(row)
        row_date = date.fromisoformat(features["data_date"])
        if row_date.isoformat() != features["data_date"]:
            raise ValueError("Baseline dates must use YYYY-MM-DD format.")
        if previous_date is not None:
            if row_date <= previous_date:
                raise ValueError("Baseline rows must have unique dates in chronological order.")
            if (row_date - previous_date).days == 1:
                expected = int(previous["produce"]) + int(previous["left"])
                if int(row["sold"]) + int(row["left"]) != expected:
                    raise ValueError(f"Baseline inventory equation fails on {row_date.isoformat()}.")
        x = validate_features(features)
        y = validate_target(row["produce"])
        examples.append((x, y))
        previous_date = row_date
        previous = row

    artifact = build_artifact(examples, "Oracle record table")
    tail = rows[-1]
    artifact["baseline_tail"] = {
        "data_date": str(tail["data_date"]),
        "produce": int(tail["produce"]),
        "left": int(tail["left"]),
    }
    artifact["baseline_rows"] = len(rows)
    return artifact


def _ensure_baseline(
    rows: list[Mapping[str, Any]] | None,
    archived_rows: list[Mapping[str, Any]] | None,
) -> dict[str, Any]:
    expected_features = list(FEATURE_COLUMNS)
    baseline: dict[str, Any] = {}
    baseline_valid = False
    if BASELINE_MODEL_PATH.exists():
        baseline = load_artifact(BASELINE_MODEL_PATH)
        baseline_valid = (
            baseline.get("features") == expected_features
            and baseline.get("target") == TARGET_COLUMN
            and isinstance(baseline.get("baseline_tail"), dict)
            and isinstance(baseline.get("baseline_rows"), int)
        )

    if not baseline_valid:
        if rows is None:
            return {"needs_baseline_rows": True}
        baseline = _build_baseline(rows)
        save_artifact(baseline, BASELINE_MODEL_PATH)

    active_valid = False
    if DEFAULT_MODEL_PATH.exists():
        active = load_artifact(DEFAULT_MODEL_PATH)
        active_valid = (
            active.get("features") == expected_features
            and active.get("target") == TARGET_COLUMN
            and isinstance(active.get("baseline_tail"), dict)
            and isinstance(active.get("baseline_rows"), int)
        )
    if not active_valid:
        if archived_rows is None:
            return {
                "needs_baseline_rows": False,
                "needs_archived_rows": True,
            }
        active = load_artifact(BASELINE_MODEL_PATH)
        previous_date = date.fromisoformat(active["baseline_tail"]["data_date"])
        previous_row: Mapping[str, Any] = active["baseline_tail"]
        for row in archived_rows:
            mapped = _database_features(row)
            row_date = date.fromisoformat(mapped["data_date"])
            if row_date <= previous_date:
                raise ValueError("Archived training rows are not ordered after the baseline.")
            if (row_date - previous_date).days == 1:
                expected = int(previous_row["produce"]) + int(previous_row["left"])
                if int(row["sold"]) + int(row["left"]) != expected:
                    raise ValueError(f"Archived inventory equation fails on {row_date.isoformat()}.")
            active["model"].learn_one(validate_features(mapped), validate_target(row["produce"]))
            previous_date = row_date
            previous_row = row
        active["trained_examples"] = int(active.get("trained_examples", 0)) + len(archived_rows)
        active["model_version"] = int(active.get("model_version", 1)) + (1 if archived_rows else 0)
        active["last_training_data"] = "Oracle record baseline + added archive recovery"
        save_artifact(active, DEFAULT_MODEL_PATH)
    return {
        "needs_baseline_rows": False,
        "needs_archived_rows": False,
        "model_version": int(baseline.get("model_version", 1)),
        "trained_examples": int(baseline.get("trained_examples", 0)),
        "baseline_tail": baseline["baseline_tail"],
    }


def _candidate_artifact(
    archived_rows: list[Mapping[str, Any]],
    current_row: Mapping[str, Any] | None,
    history_rows: list[Mapping[str, Any]],
) -> dict[str, Any]:
    if not BASELINE_MODEL_PATH.exists():
        raise FileNotFoundError("The baseline checkpoint is missing; restore it from Oracle record.")
    artifact = load_artifact(BASELINE_MODEL_PATH)
    rows = [*archived_rows]
    if current_row is not None:
        rows.append(current_row)

    previous_date = date.fromisoformat(artifact["baseline_tail"]["data_date"])
    previous_row: Mapping[str, Any] = artifact["baseline_tail"]
    for row in rows:
        mapped = _database_features(row)
        row_date = date.fromisoformat(mapped["data_date"])
        if row_date.isoformat() != mapped["data_date"] or row_date <= previous_date:
            raise ValueError("New training rows must have strictly increasing dates after the baseline.")
        if (row_date - previous_date).days == 1:
            expected = int(previous_row["produce"]) + int(previous_row["left"])
            if int(row["sold"]) + int(row["left"]) != expected:
                raise ValueError(f"Inventory equation fails on {row_date.isoformat()}.")
        x = validate_features(mapped)
        y = validate_target(row["produce"])
        artifact["model"].learn_one(x, y)
        previous_date = row_date
        previous_row = row

    artifact["trained_examples"] = int(artifact.get("trained_examples", 0)) + len(rows)
    artifact["model_version"] = int(artifact.get("model_version", 1)) + (1 if rows else 0)
    artifact["last_candidate_trained_at"] = datetime.now().astimezone().isoformat()
    artifact["candidate_archived_rows"] = len(archived_rows)
    artifact["candidate_baseline_tail"] = artifact["baseline_tail"]["data_date"]
    artifact["candidate_previous_archive_tail"] = (
        str(archived_rows[-1]["data_date"]) if archived_rows else artifact["baseline_tail"]["data_date"]
    )
    artifact["candidate_last_date"] = (
        str(current_row["data_date"])
        if current_row is not None
        else (str(archived_rows[-1]["data_date"]) if archived_rows else artifact["baseline_tail"]["data_date"])
    )
    save_artifact(artifact, CANDIDATE_MODEL_PATH)

    plot_rows = history_rows[-20:]
    save_production_plot(
        [None] * len(plot_rows),
        output_path=CANDIDATE_PLOT_PATH,
        title="Staged model · candidate training progress",
        actual_values=[validate_target(row["produce"]) for row in plot_rows],
    )
    return artifact


def _candidate_matches_archive(
    artifact: Mapping[str, Any],
    archive_tail: Mapping[str, Any] | None,
    current_row: Mapping[str, Any] | None,
    baseline_tail: Mapping[str, Any],
) -> bool:
    if artifact.get("candidate_baseline_tail") != baseline_tail["data_date"]:
        return False
    committed_tail = str(archive_tail["data_date"]) if archive_tail else baseline_tail["data_date"]
    if artifact.get("candidate_last_date") == committed_tail:
        return True
    return bool(
        current_row
        and artifact.get("candidate_last_date") == str(current_row["data_date"])
        and artifact.get("candidate_previous_archive_tail") == committed_tail
    )


def _candidate_step(
    archive_tail: Mapping[str, Any] | None,
    current_row: Mapping[str, Any],
    history_rows: list[Mapping[str, Any]],
    archived_rows: list[Mapping[str, Any]] | None,
) -> dict[str, Any]:
    if not BASELINE_MODEL_PATH.exists():
        raise FileNotFoundError("The baseline checkpoint is missing; restore it from Oracle record.")
    baseline = load_artifact(BASELINE_MODEL_PATH)
    if CANDIDATE_MODEL_PATH.exists():
        candidate = load_artifact(CANDIDATE_MODEL_PATH)
        if _candidate_matches_archive(candidate, archive_tail, current_row, baseline["baseline_tail"]):
            committed_tail = str(archive_tail["data_date"]) if archive_tail else baseline["baseline_tail"]["data_date"]
            if candidate.get("candidate_last_date") == str(current_row["data_date"]):
                artifact = candidate
            else:
                row_date = date.fromisoformat(str(current_row["data_date"]))
                previous = date.fromisoformat(committed_tail)
                if row_date <= previous:
                    raise ValueError("Pending row date is not after the processed archive.")
                if (row_date - previous).days == 1:
                    previous_record = archive_tail or baseline["baseline_tail"]
                    expected = int(previous_record["produce"]) + int(previous_record["left"])
                    if int(current_row["sold"]) + int(current_row["left"]) != expected:
                        raise ValueError(f"Inventory equation fails on {row_date.isoformat()}.")
                features = validate_features(_database_features(current_row))
                candidate["model"].learn_one(features, validate_target(current_row["produce"]))
                candidate["trained_examples"] = int(candidate.get("trained_examples", 0)) + 1
                candidate["model_version"] = int(candidate.get("model_version", 1)) + 1
                candidate["candidate_last_date"] = str(current_row["data_date"])
                candidate["candidate_previous_archive_tail"] = committed_tail
                candidate["candidate_archived_rows"] = int(candidate.get("candidate_archived_rows", 0))
                candidate["last_candidate_trained_at"] = datetime.now().astimezone().isoformat()
                artifact = candidate
                save_artifact(artifact, CANDIDATE_MODEL_PATH)
            _save_candidate_plot(history_rows, artifact)
            return artifact

    if archived_rows is None:
        return {"needs_archive_rows": True}
    artifact = _candidate_artifact(archived_rows, current_row, history_rows)
    return artifact


def _save_candidate_plot(history_rows: list[Mapping[str, Any]], artifact: Mapping[str, Any]) -> None:
    plot_rows = history_rows[-20:]
    save_production_plot(
        [None] * len(plot_rows),
        output_path=CANDIDATE_PLOT_PATH,
        title="Staged model · candidate training progress",
        actual_values=[validate_target(row["produce"]) for row in plot_rows],
    )


def _candidate_for_promotion(
    archive_tail: Mapping[str, Any] | None,
    history_rows: list[Mapping[str, Any]],
    archived_rows: list[Mapping[str, Any]] | None,
) -> dict[str, Any]:
    baseline = load_artifact(BASELINE_MODEL_PATH)
    if CANDIDATE_MODEL_PATH.exists():
        candidate = load_artifact(CANDIDATE_MODEL_PATH)
        if _candidate_matches_archive(candidate, archive_tail, None, baseline["baseline_tail"]):
            _save_candidate_plot(history_rows, candidate)
            return candidate
    if archived_rows is None:
        return {"needs_archive_rows": True}
    return _candidate_artifact(archived_rows, None, history_rows)


def _model_status() -> dict[str, Any]:
    if not DEFAULT_MODEL_PATH.exists():
        raise FileNotFoundError("The active model checkpoint is missing.")
    artifact = load_artifact(DEFAULT_MODEL_PATH)
    monitor = load_artifact(MONITOR_PATH) if MONITOR_PATH.exists() else {}
    errors = list(artifact.get("recent_errors", []))
    feedback_count = int(artifact.get("feedback_count", 0))
    errors = errors[-feedback_count:] if feedback_count else []
    mae = sum(errors) / len(errors) if errors else None
    rmse = (sum(float(error) ** 2 for error in errors) / len(errors)) ** 0.5 if errors else None
    return {
        "success": True,
        "model": {
            "name": "Hoeffding Adaptive Tree Regressor + StandardScaler",
            "version": int(artifact.get("model_version", 1)),
            "trained_examples": int(artifact.get("trained_examples", 0)),
            "baseline_rows": int(artifact.get("baseline_rows", 0)),
            "training_source": artifact.get("last_training_data", "Oracle record table"),
            "trained_at": artifact.get("last_trained_at"),
        },
        "performance": {
            "feedback_count": feedback_count,
            "mae": None if mae is None else round(mae, 3),
            "rmse": None if rmse is None else round(rmse, 3),
        },
        "drift": {
            "context_events": int(monitor.get("context_drift_events", 0)),
            "last_context_drift_features": monitor.get("last_context_drift_features", []),
            "last_context_drift_at": monitor.get("last_context_drift_at"),
            "retrain_pending": bool(monitor.get("context_retrain_pending", False)),
            "retrain_feedback_count": int(monitor.get("context_feedback_count", 0)),
            "last_error_drift": bool(
                monitor.get("error_detector") and monitor["error_detector"].drift_detected
            ),
        },
        "baseline_tail": artifact.get("baseline_tail"),
        "data": {"drift_rows_remaining": max(0, len(_read_drift_csv()) - _drift_cursor())},
    }


def _promote_candidate(artifact: Mapping[str, Any]) -> dict[str, Any]:
    DEFAULT_MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
    DEFAULT_PLOT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(prefix=".active-model-", dir=DEFAULT_MODEL_PATH.parent, delete=False) as stream:
        model_backup = Path(stream.name)
    with tempfile.NamedTemporaryFile(prefix=".active-plot-", dir=DEFAULT_PLOT_PATH.parent, delete=False) as stream:
        plot_backup = Path(stream.name)
    had_model = DEFAULT_MODEL_PATH.exists()
    had_plot = DEFAULT_PLOT_PATH.exists()
    model_backup_ready = False
    plot_backup_ready = False
    try:
        if had_model:
            shutil.copy2(DEFAULT_MODEL_PATH, model_backup)
            model_backup_ready = True
        if had_plot:
            shutil.copy2(DEFAULT_PLOT_PATH, plot_backup)
            plot_backup_ready = True
        os.replace(CANDIDATE_MODEL_PATH, DEFAULT_MODEL_PATH)
        os.replace(CANDIDATE_PLOT_PATH, DEFAULT_PLOT_PATH)
    except Exception:
        if model_backup_ready and model_backup.exists():
            os.replace(model_backup, DEFAULT_MODEL_PATH)
        elif not had_model and DEFAULT_MODEL_PATH.exists():
            DEFAULT_MODEL_PATH.unlink()
        if plot_backup_ready and plot_backup.exists():
            os.replace(plot_backup, DEFAULT_PLOT_PATH)
        elif not had_plot and DEFAULT_PLOT_PATH.exists():
            DEFAULT_PLOT_PATH.unlink()
        raise
    finally:
        if model_backup.exists():
            model_backup.unlink()
        if plot_backup.exists():
            plot_backup.unlink()
    return {
        "success": True,
        "model_version": int(artifact["model_version"]),
        "trained_examples": int(artifact["trained_examples"]),
        "plot_version": DEFAULT_PLOT_PATH.stat().st_mtime_ns,
    }


def handle(payload: Mapping[str, Any]) -> dict[str, Any]:
    action = payload.get("action")
    with exclusive_api_lock():
        if action == "ensure_baseline":
            baseline_rows = payload.get("baseline_rows")
            archived_rows = payload.get("archived_rows")
            if baseline_rows is not None and not isinstance(baseline_rows, list):
                raise ValueError("baseline_rows must be a list.")
            if archived_rows is not None and not isinstance(archived_rows, list):
                raise ValueError("archived_rows must be a list.")
            return {
                "success": True,
                **_ensure_baseline(baseline_rows, archived_rows),
            }

        if action == "model_status":
            return _model_status()

        if action == "oracle_monitor":
            row = payload.get("record")
            if not isinstance(row, dict):
                raise ValueError("A labeled Oracle record is required.")
            service = ProductionModelService(DEFAULT_MODEL_PATH)
            features = {
                name: row[name]
                for name in FEATURE_COLUMNS
            }
            result = service.monitor_labeled_record(features, row[TARGET_COLUMN])
            result["success"] = True
            result["triggered"] = bool(
                result["context_retrain_due"] or result["error_drift_detected"]
            )
            return result

        if action == "drift_sample":
            records = _read_drift_csv()
            cursor = _drift_cursor()
            if cursor >= len(records):
                raise ValueError("The drift fixture has no more records.")
            record = records[cursor]
            cleaned = {
                "data_date": date.fromisoformat(record["data_date"]).isoformat(),
                "price": float(record["price"]),
                "sold": int(record["sold"]),
                "left": int(record["left"]),
                "profit": float(record["profit"]),
                "special_occasion": int(record["special_occasion"]),
                "produce": int(record[TARGET_COLUMN]),
            }
            return {
                "success": True,
                "index": cursor,
                "remaining": len(records) - cursor,
                "record": cleaned,
            }

        if action == "drift_ack":
            cursor = _drift_cursor()
            index = payload.get("index")
            if not isinstance(index, int) or index != cursor:
                raise ValueError("The drift fixture cursor changed; reload before acknowledging.")
            _atomic_json_write(STATE_PATH, {"drift_csv_cursor": cursor + 1})
            return {
                "success": True,
                "drift_rows_remaining": max(0, len(_read_drift_csv()) - cursor - 1),
            }

        if action == "candidate_step":
            archived = payload.get("archived_rows")
            archive_tail = payload.get("archive_tail")
            current = payload.get("current_row")
            history = payload.get("history_rows")
            if (
                (archived is not None and not isinstance(archived, list))
                or (archive_tail is not None and not isinstance(archive_tail, dict))
                or not isinstance(current, dict)
                or not isinstance(history, list)
            ):
                raise ValueError("Candidate step requires archive status, one pending row, and plot history.")
            if not history or history[-1].get("data_date") != current.get("data_date"):
                history = [*history, current]
            artifact = _candidate_step(archive_tail, current, history, archived)
            if artifact.get("needs_archive_rows"):
                return {"success": True, "needs_archive_rows": True}
            return {
                "success": True,
                "model_version": int(artifact["model_version"]),
                "trained_examples": int(artifact["trained_examples"]),
                "plot_version": CANDIDATE_PLOT_PATH.stat().st_mtime_ns,
            }

        if action == "candidate_promote":
            archived = payload.get("archived_rows")
            archive_tail = payload.get("archive_tail")
            history = payload.get("history_rows")
            if (
                (archived is not None and not isinstance(archived, list))
                or (archive_tail is not None and not isinstance(archive_tail, dict))
                or not isinstance(history, list)
            ):
                raise ValueError("Candidate promotion requires archive status and chart history.")
            artifact = _candidate_for_promotion(archive_tail, history, archived)
            if artifact.get("needs_archive_rows"):
                return {"success": True, "needs_archive_rows": True}
            return _promote_candidate(artifact)

        if action == "plot_refresh":
            rows = payload.get("history_rows")
            if not isinstance(rows, list):
                raise ValueError("Plot refresh requires Oracle processed rows.")
            save_production_plot(
                [None] * len(rows),
                output_path=DEFAULT_PLOT_PATH,
                title="Recent production · processed Oracle data",
                actual_values=[validate_target(row["produce"]) for row in rows],
            )
            return {"success": True, "plot_version": DEFAULT_PLOT_PATH.stat().st_mtime_ns}

    raise ValueError("Unsupported API action.")


def main() -> None:
    try:
        payload = json.load(sys.stdin)
        if not isinstance(payload, dict):
            raise ValueError("The request body must be a JSON object.")
        print(json.dumps(handle(payload), allow_nan=False))
    except FileNotFoundError as exc:
        print(json.dumps({"success": False, "error": str(exc), "http_status": 503}))
    except (ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
        print(json.dumps({"success": False, "error": str(exc), "http_status": 400}))
    except Exception as exc:
        print(json.dumps({"success": False, "error": str(exc), "http_status": 500}))
        raise


if __name__ == "__main__":
    main()
