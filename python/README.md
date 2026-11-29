# INKLearn River model and Oracle bridge

The website's authenticated PHP API owns Oracle connections and transactions. Python receives structured records from PHP over JSON stdin/stdout and owns model validation, ADWIN monitoring, candidate model training, and plot generation. Oracle is the authoritative source for baseline, pending, and processed labeled data.

## Oracle tables and field mapping

The PHP repository uses these schema-owner tables:

- `record`: read-only baseline training data. Read only to reconstruct a missing/incompatible baseline checkpoint.
- `temp`: pending labeled records.
- `added`: processed records used for candidate recovery and record keeping.

The seven shared fields are `data_date`, `price`, `sold`, `left`, `profit`, `special_occasion`, and `produce`. The model feature set is `price`, `sold`, `left`, `profit`, `special_occasion`; `produce` is the target. `special_occasion` is represented as integer `0`/`1` in the database and normalized to boolean for River. Dates order rows but are not model features.

For consecutive days, the application enforces:

```text
today.sold + today.left == yesterday.produce + yesterday.left
```

Non-consecutive records cannot be verified against this equation without intervening days. The first baseline row has no preceding row available to check.

## Model and modules

- `model_core.py` creates the `StandardScaler | HoeffdingAdaptiveTreeRegressor` pipeline, validates model fields, and safely saves trusted local pickle checkpoints atomically.
- `predictor.py` predicts and monitors labeled rows. Separate per-feature ADWIN detectors monitor normalized feature values; a separate ADWIN detector monitors clipped normalized prediction error. Context drift becomes actionable after 20 labeled rows. Error drift can request processing directly.
- `api.py` is the PHP JSON bridge. Its Oracle-facing actions receive baseline/archived/pending/history records from PHP; Python never connects to Oracle.
- `train_model.py` trains a local development checkpoint from the seven-column CSV fixture.
- `generate_data.py` produces synthetic fixtures and supports a changed data regime.
- `plot_production.py` writes the active or candidate production plot.

River is pinned at **0.26.1**. The adaptive tree uses `grace_period=30`, `delta=1e-5`, `leaf_prediction="adaptive"`, `drift_window_threshold=20`, and `seed=42`. ADWIN uses `delta=0.002`, `grace_period=20`. Drift alerts are demonstration signals, not proof of concept drift or improved model quality.

## Checkpoint lifecycle

- `models/ink_production_model_baseline.pkl`: immutable baseline reconstructed from Oracle `record` if missing or schema-incompatible.
- `models/ink_production_model.pkl`: active model served for current scoring.
- `models/ink_production_model_candidate.pkl`: staged model being updated from labeled queue rows.
- `models/drift_monitor.pkl`: detector state; it is separate from active model weights.

If active model state is missing/incompatible, Python rebuilds from the baseline checkpoint plus Oracle `added`. It does not replay `record` into an already valid baseline checkpoint. If a candidate checkpoint is missing or out of sync, it is rebuilt from baseline plus all processed `added` rows, then the current pending row.

During ordinary queue operation, candidate state is persisted after each row. A retry where candidate training succeeded but the Oracle table move did not is recognized by the candidate's last-row metadata, so the pending record is not learned twice. After candidate update and plot, PHP atomically inserts the row into `added` and deletes it from `temp`. That Oracle transaction cannot include a Python file write. The browser waits a full three seconds before requesting the next row. After confirming the queue is empty, the candidate model and final plot are promoted to active files.

## Local CSV development

The checked-in `data/ink_production_data.csv` and `data/ink_production_drift_demo.csv` each use the same seven headers as Oracle. Both are synthetic fixtures and are not the live website data source. The drift fixture changes regime after row 700.

Use the project Python environment:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe train_model.py --data data\ink_production_data.csv --model models\local_test_model.pkl
```

Do not use the CLI to overwrite `models/ink_production_model.pkl` during website operation; use the staged Oracle candidate flow.

Example feature object:

```json
{
  "price": 103.5,
  "sold": 72,
  "left": 31,
  "profit": 145.2,
  "special_occasion": 0
}
```

The local `predictor.py` CLI is for isolated development, not the Oracle queue workflow. It accepts the five features and a labeled target via its `observe` command. The admin website queues full seven-column labeled records and lets PHP manage their Oracle lifecycle.

## Apache environment

PHP reads the database connection from the Apache process environment:

- `INKLEARN_DB_USERNAME` (optional; defaults to `inkolearn`)
- `INKLEARN_DB_PASSWORD` (required; no password is committed)
- `INKLEARN_DB_CONNECT_STRING` (optional; defaults to `//127.0.0.1:1521/XE`)
- `INKLEARN_PYTHON` (optional; defaults to the project `.venv` interpreter)

Set secrets outside the document root/source control and restart Apache. The configured local PHP OCI8 extension has previously failed to load with `The specified procedure could not be found`; verify the Apache PHP runtime and a harmless query before considering the integration connected.

## Plot outputs

- `../plot/production_plot.png`: newest processed actual-production rows in chronological order.
- `../plot/production_plot_candidate.png`: staged candidate progress plot. It is not the active model plot until successful queue completion.

Plots are cache-busted by the dashboard. The demo has no always-on background worker; synthetic rows are generated and queued through the admin page.

## Data safety

Only load trusted model pickle files; pickle deserialization can execute code. Do not put database credentials in Python files or pass them through browser requests. Keep Python source/data/checkpoints inaccessible over HTTP using `python/.htaccess`. Synthetic drift rows are illustrative and must not be presented as actual company records.
