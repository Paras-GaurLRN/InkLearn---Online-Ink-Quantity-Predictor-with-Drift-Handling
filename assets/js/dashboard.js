document.addEventListener('DOMContentLoaded', () => {
    const form = document.getElementById('observationForm');
    const formMessage = document.getElementById('formMessage');
    const recordsBody = document.getElementById('stagedRecords');
    const stagedCount = document.getElementById('stagedCount');
    const predictButton = document.getElementById('predictButton');
    const queueOnlyButton = document.getElementById('queueOnlyButton');
    const prefillButton = document.getElementById('prefillButton');
    const generateAndProcessButton = document.getElementById('generateAndProcessButton');
    const processDriftButton = document.getElementById('processDriftButton');
    const processQueueButton = document.getElementById('processQueueButton');
    const refreshPlotButton = document.getElementById('refreshPlotButton');
    const priorDayInfo = document.getElementById('priorDayInfo');
    const observationDateInput = document.getElementById('observationDate');
    const csrfToken = document.querySelector('meta[name="csrf-token"]').content;

    let busy = false;
    let candidateProgress = false;
    let nextDate = '';
    let priorRecord = null;

    function valueOf(id) {
        return Number(document.getElementById(id).value);
    }

    function escapeHtml(value) {
        return String(value).replace(/[&<>"']/g, (character) => ({
            '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#039;'
        })[character]);
    }

    function showMessage(message, kind) {
        formMessage.textContent = message;
        formMessage.className = `form-message ${kind}`;
    }

    function setBusy(value) {
        busy = value;
        predictButton.disabled = value;
        if (queueOnlyButton) queueOnlyButton.disabled = value;
        if (prefillButton) prefillButton.disabled = value;
        if (generateAndProcessButton) generateAndProcessButton.disabled = value;
        if (processDriftButton) processDriftButton.disabled = value;
        if (processQueueButton) processQueueButton.disabled = value;
        if (refreshPlotButton) refreshPlotButton.disabled = value;
    }

    async function readApiResponse(response) {
        let result;
        try {
            result = await response.json();
        } catch (e) {
            throw new Error(`Server returned HTTP ${response.status}: Invalid JSON response.`);
        }
        if (!response.ok || !result.success) {
            throw new Error(result.error || 'The request failed.');
        }
        return result;
    }

    async function getApi(action) {
        const response = await fetch(`api.php?action=${encodeURIComponent(action)}`, {
            headers: { 'X-Requested-With': 'XMLHttpRequest' },
            cache: 'no-store'
        });
        return readApiResponse(response);
    }

    async function postApi(action, data = {}) {
        const response = await fetch('api.php', {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'X-Requested-With': 'XMLHttpRequest'
            },
            body: JSON.stringify({ action, csrf_token: csrfToken, ...data })
        });
        return readApiResponse(response);
    }

    function validateRecord() {
        const date = observationDateInput.value;
        const numberIds = ['price', 'amountSold', 'amountLeft', 'profit', 'produce'];
        if (!date || numberIds.some((id) => {
            const field = document.getElementById(id);
            return field.value.trim() === '' || !Number.isFinite(Number(field.value));
        })) {
            showMessage('Enter a date and valid numeric values for every field.', 'message-error');
            return false;
        }
        if (valueOf('price') <= 0 ||
            !Number.isInteger(valueOf('amountSold')) || valueOf('amountSold') < 1 ||
            !Number.isInteger(valueOf('amountLeft')) || valueOf('amountLeft') < 0 ||
            !Number.isInteger(valueOf('produce')) || valueOf('produce') < 1) {
            showMessage('Price must be positive; sold and produce must be positive whole units, and left must be non-negative.', 'message-error');
            return false;
        }
        if (nextDate && date < nextDate) {
            showMessage(`Choose a date on or after ${nextDate}; new rows follow the Oracle stream order.`, 'message-error');
            return false;
        }
        if (priorRecord && priorRecord.available_stock !== undefined) {
            const sum = valueOf('amountSold') + valueOf('amountLeft');
            if (sum !== priorRecord.available_stock) {
                showMessage(`Daily balance constraint failed: Sold (${valueOf('amountSold')}) + Left (${valueOf('amountLeft')}) = ${sum}, but must equal yesterday's produce + left (${priorRecord.available_stock}).`, 'message-error');
                return false;
            }
        }
        return true;
    }

    function formRecord() {
        return {
            data_date: observationDateInput.value,
            price: valueOf('price'),
            sold: valueOf('amountSold'),
            left: valueOf('amountLeft'),
            profit: valueOf('profit'),
            special_occasion: document.getElementById('specialOccasion').checked ? 1 : 0,
            produce: valueOf('produce')
        };
    }

    function prefillValidSample() {
        if (!priorRecord) return;
        const available = priorRecord.available_stock;
        const sold = Math.max(1, Math.min(available - 10, Math.round(available * 0.65)));
        const left = available - sold;
        const price = Math.round((140 + Math.random() * 20) * 100) / 100;
        const profit = Math.round((80 + Math.random() * 60) * 100) / 100;
        const produce = Math.max(20, Math.round(available * 0.8 + (Math.random() * 20 - 10)));

        observationDateInput.value = nextDate;
        document.getElementById('price').value = price.toFixed(2);
        document.getElementById('amountSold').value = sold;
        document.getElementById('amountLeft').value = left;
        document.getElementById('profit').value = profit.toFixed(2);
        document.getElementById('produce').value = produce;
        document.getElementById('specialOccasion').checked = false;

        showMessage(`Pre-filled valid record for ${nextDate} satisfying sold (${sold}) + left (${left}) = ${available}.`, 'message-success');
    }

    function refreshPlot(version, candidate = false) {
        const plot = document.getElementById('productionPlot');
        const file = candidate ? 'production_plot_candidate.png' : 'production_plot.png';
        candidateProgress = candidate;
        plot.src = `../plot/${file}?v=${encodeURIComponent(version || Date.now())}`;
        document.getElementById('plotUpdatedAt').textContent = candidate
            ? 'Staged candidate progress · active model unchanged'
            : 'Active model plot (synced with Oracle added table)';
        const plotBadge = document.getElementById('plotBadge');
        if (plotBadge) {
            plotBadge.textContent = candidate ? 'STAGED CANDIDATE' : 'ORACLE ARCHIVE';
            plotBadge.style.background = candidate ? '#fef3c7' : '';
            plotBadge.style.color = candidate ? '#b45309' : '';
        }
    }

    function renderEvents(events) {
        stagedCount.textContent = `${events.length} shown`;
        if (!events.length) {
            recordsBody.innerHTML = '<tr class="empty-row"><td colspan="7">No rows have been archived in <code>added</code> yet.</td></tr>';
            return;
        }
        recordsBody.innerHTML = events.map((event) => `
            <tr>
                <td><strong>${escapeHtml(event.data_date)}</strong></td>
                <td>$${Number(event.price).toFixed(2)}</td>
                <td>${Number(event.sold).toLocaleString()}</td>
                <td>${Number(event.left).toLocaleString()}</td>
                <td>$${Number(event.profit).toFixed(2)}</td>
                <td><strong>${Number(event.produce).toLocaleString()}</strong></td>
                <td><span class="local-tag" style="background:#dcfce7; color:#15803d; border:1px solid #bbf7d0;">ARCHIVED</span></td>
            </tr>
        `).join('');
    }

    function updateDashboard(data) {
        const model = data.model;
        const performance = data.performance;
        const drift = data.drift;
        const source = data.data;

        nextDate = source.next_date;
        priorRecord = data.prior_record || null;

        if (observationDateInput) {
            observationDateInput.min = nextDate;
            if (!observationDateInput.value || observationDateInput.value < nextDate) {
                observationDateInput.value = nextDate;
            }
        }

        if (priorDayInfo) {
            if (priorRecord) {
                priorDayInfo.innerHTML = `Prior day: <strong>${escapeHtml(priorRecord.data_date)}</strong> &middot; Available stock: <strong>${priorRecord.available_stock} units</strong> (Produce ${priorRecord.produce} + Left ${priorRecord.left}).<br>Consecutive rule: <strong>Sold + Left must equal ${priorRecord.available_stock}</strong>.`;
            } else {
                priorDayInfo.innerHTML = `First record in stream &middot; Starting from date <strong>${escapeHtml(nextDate)}</strong>.`;
            }
        }

        document.getElementById('modelStatusPill').textContent = 'CONNECTED';
        document.getElementById('modelStatusPill').className = 'status-pill status-connected';
        document.getElementById('modelStatus').textContent = 'Ready for predictions';
        document.getElementById('modelSummary').textContent = model.name;

        document.getElementById('predictionMetric').textContent = data.latest_prediction === null
            ? '—'
            : Number(data.latest_prediction).toLocaleString();
        document.getElementById('predictionCount').textContent = `${source.pending_rows} pending`;
        document.getElementById('savedRecordCount').textContent = source.pending_rows.toLocaleString();

        document.getElementById('maeMetric').textContent = performance.mae === null
            ? '—'
            : Number(performance.mae).toFixed(2);
        document.getElementById('feedbackCount').textContent = performance.feedback_count.toLocaleString();

        document.getElementById('modelVersionMetric').textContent = `Version ${model.version}`;
        document.getElementById('trainedCount').textContent = model.trained_examples.toLocaleString();

        document.getElementById('csvSourceSummary').textContent = `${source.training_rows.toLocaleString()} baseline rows`;
        document.getElementById('incomingStatus').textContent = `${source.pending_rows.toLocaleString()} PENDING · ${source.processed_rows.toLocaleString()} ARCHIVED`;
        document.getElementById('contextDriftCount').textContent = `${drift.context_events} CONTEXT EVENTS`;

        const driftRemainingSpan = document.getElementById('driftRemaining');
        if (driftRemainingSpan) driftRemainingSpan.textContent = source.pending_rows.toLocaleString();
        const sourceRowsSpan = document.getElementById('sourceRowsRemaining');
        if (sourceRowsSpan) sourceRowsSpan.textContent = source.drift_rows_remaining.toLocaleString();

        document.getElementById('bannerRecordCount').textContent = source.training_rows.toLocaleString();
        document.getElementById('bannerPendingCount').textContent = source.pending_rows.toLocaleString();
        document.getElementById('bannerProcessedCount').textContent = source.processed_rows.toLocaleString();
        document.getElementById('bannerModelVersion').textContent = `Version ${model.version}`;

        document.getElementById('driftMetricStatus').textContent = drift.last_error_drift
            ? 'Prediction-error drift detected'
            : 'Monitoring online';
        document.getElementById('updateStatus').textContent = source.pending_rows
            ? `${source.pending_rows} ROWS IN QUEUE`
            : `${model.trained_examples.toLocaleString()} EXAMPLES LEARNED`;

        if (!candidateProgress) refreshPlot(data.plot_version);
        renderEvents(data.recent_events);
    }

    async function loadDashboard() {
        try {
            const data = await getApi('status');
            updateDashboard(data);
        } catch (error) {
            document.getElementById('modelStatusPill').textContent = 'UNAVAILABLE';
            document.getElementById('modelStatusPill').className = 'status-pill status-pending';
            document.getElementById('modelStatus').textContent = 'Oracle/model service unavailable';
            showMessage(error.message, 'message-error');
        }
    }

    async function processQueue() {
        let complete = false;
        while (!complete) {
            showMessage('Processing pending row on candidate model…', 'message-success');
            const result = await postApi('process_next');
            complete = result.complete;
            if (complete) {
                candidateProgress = false;
                document.getElementById('predictionNote').textContent = 'Queue complete · candidate model promoted';
                refreshPlot(result.model.plot_version, false);
                showMessage('All queued rows were archived in Oracle table `added`. The candidate model and plot are now active.', 'message-success');
            } else {
                refreshPlot(result.candidate.plot_version, true);
                showMessage(`Row ${result.record.data_date} learned by candidate model & transferred to Oracle 'added' (${result.remaining} remaining).`, 'message-success');
            }
            await loadDashboard();
        }
    }

    async function submitRecord(event) {
        event.preventDefault();
        if (busy || !validateRecord()) return;
        setBusy(true);
        showMessage('Scoring observation and enqueueing in Oracle temp table…', 'message-success');
        try {
            const record = formRecord();
            const result = await postApi('enqueue', { record });
            document.getElementById('predictionValue').textContent = Number(result.monitor.prediction).toLocaleString();
            document.getElementById('predictionNote').textContent = `Model prediction: ${result.monitor.prediction} units`;
            document.getElementById('predictionMetric').textContent = Number(result.monitor.prediction).toLocaleString();
            showMessage(`Observation for ${result.record.data_date} queued into Oracle 'temp'. Starting candidate learning…`, 'message-success');
            await loadDashboard();
            await processQueue();
        } catch (error) {
            showMessage(error.message, 'message-error');
        } finally {
            setBusy(false);
        }
    }

    async function queueOnlyRecord() {
        if (busy || !validateRecord()) return;
        setBusy(true);
        showMessage('Enqueueing record in Oracle temp table…', 'message-success');
        try {
            const record = formRecord();
            const result = await postApi('enqueue', { record });
            document.getElementById('predictionValue').textContent = Number(result.monitor.prediction).toLocaleString();
            document.getElementById('predictionNote').textContent = `Model prediction: ${result.monitor.prediction} units`;
            document.getElementById('predictionMetric').textContent = Number(result.monitor.prediction).toLocaleString();
            showMessage(`Observation for ${result.record.data_date} successfully queued into Oracle 'temp' table (${result.pending_rows} now pending).`, 'message-success');
            await loadDashboard();
        } catch (error) {
            showMessage(error.message, 'message-error');
        } finally {
            setBusy(false);
        }
    }

    async function generateAndProcessDrift() {
        if (busy) return;
        setBusy(true);
        showMessage('Generating synthetic shifted row into Oracle temp table…', 'message-success');
        try {
            const result = await postApi('drift_next');
            document.getElementById('predictionValue').textContent = Number(result.monitor.prediction).toLocaleString();
            document.getElementById('predictionNote').textContent = `Synthetic row · Target: ${result.record.produce}`;
            document.getElementById('predictionMetric').textContent = Number(result.monitor.prediction).toLocaleString();
            showMessage(`Generated row for ${result.record.data_date} and queued in 'temp'. Now running candidate training & augment to 'added'…`, 'message-success');
            await loadDashboard();
            await processQueue();
        } catch (error) {
            showMessage(error.message, 'message-error');
        } finally {
            setBusy(false);
        }
    }

    async function generateDriftQueueOnly() {
        if (busy) return;
        setBusy(true);
        try {
            const result = await postApi('drift_next');
            document.getElementById('predictionValue').textContent = Number(result.monitor.prediction).toLocaleString();
            document.getElementById('predictionNote').textContent = `Synthetic row queued in temp`;
            showMessage(`Generated row for ${result.record.data_date} into Oracle 'temp' (${result.pending_rows} pending).`, 'message-success');
            await loadDashboard();
        } catch (error) {
            showMessage(error.message, 'message-error');
        } finally {
            setBusy(false);
        }
    }

    async function processPendingQueue() {
        if (busy) return;
        setBusy(true);
        try {
            await processQueue();
        } catch (error) {
            showMessage(`${error.message} Pending database rows were retained; active model unchanged.`, 'message-error');
            await loadDashboard();
        } finally {
            setBusy(false);
        }
    }

    form.addEventListener('submit', submitRecord);
    if (queueOnlyButton) queueOnlyButton.addEventListener('click', queueOnlyRecord);
    if (prefillButton) prefillButton.addEventListener('click', prefillValidSample);
    if (generateAndProcessButton) generateAndProcessButton.addEventListener('click', generateAndProcessDrift);
    if (processDriftButton) processDriftButton.addEventListener('click', generateDriftQueueOnly);
    if (processQueueButton) processQueueButton.addEventListener('click', processPendingQueue);
    if (refreshPlotButton) refreshPlotButton.addEventListener('click', () => {
        refreshPlot(Date.now(), false);
        showMessage('Production chart refreshed from Oracle archive.', 'message-success');
    });

    loadDashboard();
});
