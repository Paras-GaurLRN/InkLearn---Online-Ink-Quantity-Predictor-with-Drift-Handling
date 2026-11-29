<?php
declare(strict_types=1);

require_once __DIR__ . '/../app/auth.php';
require_admin();

$displayName = htmlspecialchars($_SESSION['display_name'] ?? 'INKO Administrator', ENT_QUOTES, 'UTF-8');
?>
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <meta name="theme-color" content="#101b26">
    <meta name="csrf-token" content="<?= htmlspecialchars(csrf_token(), ENT_QUOTES, 'UTF-8') ?>">
    <title>Model workspace — INKO</title>
    <link rel="stylesheet" href="../assets/css/site.css">
    <style>
        .prior-day-info {
            margin: 0 0 12px;
            padding: 9px 12px;
            background: #f0fdf4;
            border: 1px solid #bbf7d0;
            border-left: 3px solid #16a34a;
            border-radius: 4px;
            font-size: 11px;
            line-height: 1.5;
            color: #166534;
        }
        .prior-day-info strong { color: #14532d; }
        .drift-actions-grid {
            display: flex;
            flex-direction: column;
            gap: 8px;
            margin: 12px 0 6px;
        }
        .drift-btn-primary {
            width: 100%;
            justify-content: center;
            font-weight: 600;
        }
        .drift-btn-row {
            display: flex;
            gap: 8px;
        }
        .drift-btn-row .button {
            flex: 1;
            justify-content: center;
            font-size: 11px;
            padding: 6px 8px;
        }
        .db-stats-bar {
            display: flex;
            flex-wrap: wrap;
            gap: 14px;
            margin-top: 6px;
            font-size: 11px;
            color: #374151;
        }
        .db-stats-bar span strong {
            color: #111827;
        }
        .status-pill.status-connected {
            background: #dcfce7;
            color: #15803d;
        }
        .status-pill.status-staged {
            background: #fef3c7;
            color: #b45309;
        }
        .connection-badge.connected {
            background: rgba(22, 163, 74, 0.12);
            color: #15803d;
            border: 1px solid rgba(22, 163, 74, 0.25);
        }
        .connection-badge.connected span {
            background: #16a34a;
        }
    </style>
</head>
<body class="admin-page dashboard-page">
    <header class="dashboard-header">
        <a class="brand" href="../index.php"><span class="brand-mark" aria-hidden="true">I</span><span>INKO<span class="brand-period">.</span></span><span class="workspace-tag">MODEL WORKSPACE</span></a>
        <div class="dashboard-user"><span><?= $displayName ?></span><a href="logout.php">Sign out <span aria-hidden="true">↗</span></a></div>
    </header>
    <main class="dashboard-main">
        <section class="dashboard-heading">
            <div>
                <p class="eyebrow eyebrow-dark">ADMIN / PRODUCTION INTELLIGENCE</p>
                <h1>Good work starts<br>with <em>good signals.</em></h1>
                <p class="dashboard-lead">A workspace for daily production observations, one-step-ahead forecasts, and model health.</p>
            </div>
            <div class="connection-badge connected" id="connectionBadge"><span></span> <strong id="connectionBadgeText">CONNECTED · ORACLE XE</strong></div>
        </section>

        <div class="demo-banner" role="note">
            <strong>Oracle Database XE Connected (<code>//127.0.0.1:1521/XE</code>)</strong>
            <span>Labeled records are queued in Oracle <code>temp</code>. Candidate training runs incrementally with staged progress; the active model and chart promote when the queue is processed.</span>
            <div class="db-stats-bar">
                <span>Baseline (<code>record</code>): <strong id="bannerRecordCount">1,000</strong></span>
                <span>Pending Queue (<code>temp</code>): <strong id="bannerPendingCount">0</strong></span>
                <span>Processed Archive (<code>added</code>): <strong id="bannerProcessedCount">0</strong></span>
                <span>Active Model: <strong id="bannerModelVersion">Version 1</strong></span>
            </div>
        </div>

        <section class="metric-grid" aria-label="Model status">
            <article class="metric-card">
                <div class="metric-label"><span>MODEL STATUS</span><span class="status-pill status-connected" id="modelStatusPill">CONNECTED</span></div>
                <strong id="modelStatus">Ready for predictions</strong><p id="modelSummary">River Hoeffding Adaptive Tree Regressor</p>
            </article>
            <article class="metric-card">
                <div class="metric-label"><span>RECENT PREDICTION</span><span class="metric-icon">↗</span></div>
                <strong><span id="predictionMetric">—</span> <small>units</small></strong><p>Next-day production · <span id="predictionCount">0 pending</span></p>
            </article>
            <article class="metric-card">
                <div class="metric-label"><span>PERFORMANCE</span><span class="metric-icon">⌁</span></div>
                <strong><span id="maeMetric">—</span> <small>MAE</small></strong><p><span id="feedbackCount">0</span> labeled examples</p>
            </article>
            <article class="metric-card">
                <div class="metric-label"><span>INCREMENTAL UPDATES</span><span class="metric-icon">⟳</span></div>
                <strong id="modelVersionMetric">Version 1</strong><p><span id="trainedCount">1,000</span> examples learned</p>
            </article>
        </section>

        <section class="dashboard-grid">
            <article class="workspace-card entry-card">
                <div class="card-heading">
                    <div><p class="eyebrow eyebrow-dark">01 / NEW OBSERVATION</p><h2>Prepare a production record</h2></div>
                    <span class="card-step">INPUT</span>
                </div>
                <p class="card-intro">Enter one labeled daily record. The current model scores it, then PHP stores it in Oracle's pending table for drift-triggered training.</p>
                <div class="data-source-row">
                    <div class="source-option source-selected"><span class="source-icon">✳</span><span><strong>Labeled record</strong><small>Validated and queued in Oracle</small></span><span class="source-check">●</span></div>
                    <div class="source-option source-disabled" aria-disabled="true"><span class="source-icon">◈</span><span><strong>Oracle baseline</strong><small id="csvSourceSummary">1,000 baseline rows</small></span><span class="source-lock">SOURCE</span></div>
                </div>

                <div class="prior-day-info" id="priorDayInfo">
                    Checking prior day inventory in Oracle…
                </div>

                <form id="observationForm" class="observation-form" novalidate>
                    <div class="field-grid">
                        <div class="field"><label for="observationDate">Record date <span class="required-mark">*</span></label><input type="date" id="observationDate" required></div>
                        <div class="field"><label for="price">Price <span class="field-unit">($)</span></label><input type="number" id="price" min="0.01" step="0.01" required></div>
                        <div class="field"><label for="amountSold">Sold <span class="field-unit">(units)</span></label><input type="number" id="amountSold" min="1" step="1" required></div>
                        <div class="field"><label for="amountLeft">Left <span class="field-unit">(units)</span></label><input type="number" id="amountLeft" min="0" step="1" required></div>
                        <div class="field"><label for="profit">Profit <span class="field-unit">($)</span></label><input type="number" id="profit" step="0.01" required></div>
                        <div class="field"><label for="produce">Produce <span class="field-unit">(next-day target)</span></label><input type="number" id="produce" min="1" step="1" required></div>
                        <label class="occasion-field" for="specialOccasion"><input type="checkbox" id="specialOccasion"><span class="custom-check"></span><span><strong>Special occasion</strong><small>Stored in Oracle as 0 or 1</small></span></label>
                    </div>
                    <p class="field-note">The target is the next day's production. Consecutive dates must satisfy: today's sold + today's left = yesterday's produce + yesterday's left.</p>
                    <p id="formMessage" class="form-message" aria-live="polite"></p>
                    <div class="form-actions" style="display:flex; gap:8px; flex-wrap:wrap; align-items:center;">
                        <button class="button button-dark" type="submit" id="predictButton">Queue &amp; process to archive <span aria-hidden="true">↗</span></button>
                        <button class="button button-outline" type="button" id="queueOnlyButton">Queue to temp only</button>
                        <button class="button button-outline" type="button" id="prefillButton">Auto-fill valid values</button>
                    </div>
                </form>
            </article>

            <div class="right-column">
                <article class="workspace-card prediction-card">
                    <div class="card-heading">
                        <div><p class="eyebrow eyebrow-dark">02 / FORECAST PREVIEW</p><h2>Next-day production</h2></div>
                        <span class="illustrative-label">LIVE MODEL</span>
                    </div>
                    <div class="preview-value"><strong id="predictionValue">—</strong><span>units</span><small id="predictionNote">No prediction requested yet.</small></div>
                    <div class="preview-divider"></div>
                    <div class="preview-detail"><span>Target field</span><strong><code>produce</code></strong></div>
                    <div class="preview-detail"><span>Forecast horizon</span><strong>1 day ahead</strong></div>
                    <div class="preview-detail"><span>Saved records</span><strong id="savedRecordCount">0</strong></div>
                    <p class="prediction-footnote">This page records labeled data. Prediction-error drift is evaluated against the current model before the row is queued.</p>
                </article>

                <article class="workspace-card drift-card">
                    <div class="card-heading">
                        <div><p class="eyebrow eyebrow-dark">03 / DATA GENERATOR</p><h2>Synthetic Stream</h2></div>
                        <span id="driftState" class="toggle-state toggle-on">READY</span>
                    </div>
                    <p class="card-intro">Generates chronological labeled rows from the shifted regime fixture. Automatically queues into Oracle <code>temp</code>, trains the candidate model with staged progress, transfers to <code>added</code>, and promotes.</p>
                    
                    <div class="drift-actions-grid">
                        <button class="button button-dark drift-next-button drift-btn-primary" id="generateAndProcessButton" type="button">⚡ Generate &amp; augment to archive <span aria-hidden="true">↻</span></button>
                        <div class="drift-btn-row">
                            <button class="button button-outline" id="processDriftButton" type="button">Queue to temp only</button>
                            <button class="button button-outline" id="processQueueButton" type="button">Process pending queue (<span id="driftRemaining">0</span>)</button>
                        </div>
                    </div>
                    <p class="drift-notice" id="driftNotice">Remaining synthetic source rows: <span id="sourceRowsRemaining">—</span></p>
                </article>
            </div>
        </section>

        <section class="workspace-card history-card">
            <div class="card-heading history-heading">
                <div>
                    <p class="eyebrow eyebrow-dark">04 / PRODUCTION TRACE</p>
                    <h2>Production Values</h2>
                    <p class="card-intro">The plot is refreshed from Oracle production history during candidate processing and final promotion.</p>
                </div>
                <div style="display:flex; align-items:center; gap:8px;">
                    <span class="illustrative-label" id="plotBadge">ORACLE ARCHIVE</span>
                    <button class="button button-outline" type="button" id="refreshPlotButton" style="font-size:11px; padding:3px 8px;">↻ Refresh</button>
                </div>
            </div>
            <div class="chart-shell">
                <img id="productionPlot" class="production-plot" src="../plot/production_plot.png" alt="Latest 20 archived production values from Oracle">
            </div>
            <div class="chart-legend">
                <span><i class="legend-dot legend-actual"></i> Actual production</span>
                <span class="chart-refresh-note" id="plotUpdatedAt">Chart generated by Python</span>
            </div>
        </section>

        <section class="status-grid">
            <article class="workspace-card status-card">
                <p class="eyebrow eyebrow-dark">05 / INCOMING DATA</p>
                <h2>Oracle tables connected</h2>
                <p>The base table is read-only for model updates; new labeled rows queue in the temporary table.</p>
                <span class="status-line"><i></i> <span id="incomingStatus">CHECKING ORACLE</span></span>
            </article>
            <article class="workspace-card status-card">
                <p class="eyebrow eyebrow-dark">06 / DRIFT MONITOR</p>
                <h2 id="driftMetricStatus">Monitoring online</h2>
                <p>Feature context and labeled prediction error use River ADWIN detectors.</p>
                <span class="status-line"><i></i> <span id="contextDriftCount">0 CONTEXT EVENTS</span></span>
            </article>
            <article class="workspace-card status-card">
                <p class="eyebrow eyebrow-dark">07 / MODEL UPDATES</p>
                <h2>Staged candidate training</h2>
                <p>Rows move atomically from pending to the processed archive. The active model is promoted only after the queue drains.</p>
                <span class="status-line"><i></i> <span id="updateStatus">READY</span></span>
            </article>
        </section>

        <section class="pending-records workspace-card">
            <div class="card-heading">
                <div><p class="eyebrow eyebrow-dark">ORACLE PROCESSED DATA</p><h2>Recent archived records (<code>added</code>)</h2></div>
                <span id="stagedCount" class="staged-count">0 processed</span>
            </div>
            <div class="table-wrap">
                <table>
                    <thead><tr><th>Record date</th><th>Price ($)</th><th>Sold</th><th>Left</th><th>Profit ($)</th><th>Produce</th><th>Status</th></tr></thead>
                    <tbody id="stagedRecords"><tr class="empty-row"><td colspan="7">Loading Oracle history…</td></tr></tbody>
                </table>
            </div>
        </section>
        <p class="dashboard-footnote">INKO model workspace · synthetic drift rows are illustrative · database connection: Oracle XE 11.2 (//127.0.0.1:1521/XE).</p>
    </main>
    <script src="../assets/js/dashboard.js?v=<?= time() ?>"></script>
</body>
</html>
