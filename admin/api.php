<?php
declare(strict_types=1);

require_once __DIR__ . '/../app/auth.php';
require_once __DIR__ . '/../app/data/OracleProductionRepository.php';
start_admin_session();
header('Content-Type: application/json; charset=UTF-8');
header('Cache-Control: no-store');

function respond(array $body, int $status = 200): never
{
    http_response_code($status);
    echo json_encode($body, JSON_UNESCAPED_SLASHES | JSON_THROW_ON_ERROR);
    exit;
}

function runPython(array $payload): array
{
    $python = getenv('INKLEARN_PYTHON') ?: __DIR__ . '/../python/.venv/Scripts/python.exe';
    $script = __DIR__ . '/../python/api.py';
    if (!is_file($python) || !is_file($script)) {
        throw new RuntimeException('Python model runtime is not installed. Follow the setup instructions in README.md.');
    }

    $descriptors = [
        0 => ['pipe', 'r'],
        1 => ['pipe', 'w'],
        2 => ['pipe', 'w'],
    ];
    $process = proc_open([$python, $script], $descriptors, $pipes, dirname(__DIR__), null, ['bypass_shell' => true]);
    if (!is_resource($process)) {
        throw new RuntimeException('Could not start the Python model service.');
    }

    fwrite($pipes[0], json_encode($payload, JSON_UNESCAPED_SLASHES | JSON_THROW_ON_ERROR));
    fclose($pipes[0]);
    $stdout = stream_get_contents($pipes[1]);
    $stderr = stream_get_contents($pipes[2]);
    fclose($pipes[1]);
    fclose($pipes[2]);
    $exitCode = proc_close($process);
    $response = json_decode(trim($stdout), true);

    if ($exitCode !== 0 || !is_array($response)) {
        error_log('INKLearn Python API failure: ' . trim((string) $stderr));
        throw new RuntimeException('The Python model service failed to return a valid response.');
    }
    if (($response['success'] ?? false) !== true) {
        throw new RuntimeException((string) ($response['error'] ?? 'The Python model service reported a failure.'));
    }
    return $response;
}

function validateDatabaseRecord(mixed $value): array
{
    if (!is_array($value)) {
        throw new InvalidArgumentException('A labeled production record is required.');
    }
    $date = $value['data_date'] ?? null;
    $parsedDate = is_string($date) ? DateTimeImmutable::createFromFormat('!Y-m-d', $date) : false;
    if (!$parsedDate || $parsedDate->format('Y-m-d') !== $date) {
        throw new InvalidArgumentException('Date must use YYYY-MM-DD format.');
    }

    foreach (['price', 'profit'] as $name) {
        if (!isset($value[$name]) || !is_numeric($value[$name]) || !is_finite((float) $value[$name])) {
            throw new InvalidArgumentException("{$name} must be a finite number.");
        }
    }
    if ((float) $value['price'] <= 0) {
        throw new InvalidArgumentException('Price must be greater than zero.');
    }
    foreach (['sold', 'left', 'produce'] as $name) {
        $number = filter_var($value[$name] ?? null, FILTER_VALIDATE_INT);
        if ($number === false || $number < ($name === 'sold' || $name === 'produce' ? 1 : 0)) {
            throw new InvalidArgumentException("{$name} must be a valid whole-number quantity.");
        }
    }
    $occasion = filter_var($value['special_occasion'] ?? null, FILTER_VALIDATE_INT);
    if (!in_array($occasion, [0, 1], true)) {
        throw new InvalidArgumentException('special_occasion must be 0 or 1.');
    }

    return [
        'data_date' => $date,
        'price' => (float) $value['price'],
        'sold' => (int) $value['sold'],
        'left' => (int) $value['left'],
        'profit' => (float) $value['profit'],
        'special_occasion' => $occasion,
        'produce' => (int) $value['produce'],
    ];
}

function readTableRow(): mixed
{
    try {
        return json_decode(file_get_contents('php://input'), true, 512, JSON_THROW_ON_ERROR);
    } catch (JsonException) {
        respond(['success' => false, 'error' => 'Request body must be valid JSON.'], 400);
    }
}

if (($_SESSION['role'] ?? null) !== 'ADMIN') {
    respond(['success' => false, 'error' => 'Admin access required.'], 403);
}

$method = $_SERVER['REQUEST_METHOD'] ?? 'GET';
$request = [];
if ($method === 'GET') {
    $action = (string) ($_GET['action'] ?? '');
    if ($action !== 'status') {
        respond(['success' => false, 'error' => 'Unsupported GET action.'], 405);
    }
} elseif ($method === 'POST') {
    $request = readTableRow();
    if (!is_array($request) || !valid_csrf_token($request['csrf_token'] ?? null)) {
        respond(['success' => false, 'error' => 'The request token is missing or expired.'], 403);
    }
    $action = (string) ($request['action'] ?? '');
    if (!in_array($action, ['enqueue', 'drift_next', 'process_next'], true)) {
        respond(['success' => false, 'error' => 'Unsupported POST action.'], 405);
    }
} else {
    respond(['success' => false, 'error' => 'GET or POST required.'], 405);
}

$lockPath = sys_get_temp_dir() . DIRECTORY_SEPARATOR . 'INKLearn_oracle_api.lock';
$lock = fopen($lockPath, 'c');
if ($lock === false || !flock($lock, LOCK_EX)) {
    respond(['success' => false, 'error' => 'Could not acquire the database processing lock.'], 503);
}

try {
    $repository = new OracleProductionRepository();
    $baseline = runPython([
        'action' => 'ensure_baseline',
    ]);
    if ($baseline['needs_baseline_rows']) {
        $baseline = runPython([
            'action' => 'ensure_baseline',
            'baseline_rows' => $repository->baselineRows(),
            'archived_rows' => $repository->processedRows(),
        ]);
    }
    if ($baseline['needs_archived_rows'] ?? false) {
        $baseline = runPython([
            'action' => 'ensure_baseline',
            'archived_rows' => $repository->processedRows(),
        ]);
    }
    $model = runPython(['action' => 'model_status']);
    if ($method === 'GET' && $action === 'status') {
        $counts = $repository->counts();
        $events = $repository->latestProcessedRows();
        $historyRows = $repository->latestChartRows();
        $plot = runPython(['action' => 'plot_refresh', 'history_rows' => $historyRows]);
        $lastNewRow = $repository->latestNewStreamRecord() ?? $model['baseline_tail'];
        $nextDate = $lastNewRow === null
            ? date('Y-m-d')
            : (new DateTimeImmutable($lastNewRow['data_date']))->modify('+1 day')->format('Y-m-d');
        respond([
            'success' => true,
            'model' => $model['model'],
            'performance' => $model['performance'],
            'drift' => $model['drift'],
            'data' => [
                'source' => 'Oracle Database XE',
                'training_rows' => $model['model']['baseline_rows'],
                'pending_rows' => $counts['pending_rows'],
                'processed_rows' => $counts['processed_rows'],
                'prediction_rows' => $counts['pending_rows'] + $counts['processed_rows'],
                'drift_rows_remaining' => $model['data']['drift_rows_remaining'],
                'next_date' => $nextDate,
            ],
            'prior_record' => $lastNewRow ? [
                'data_date' => $lastNewRow['data_date'],
                'produce' => (int) $lastNewRow['produce'],
                'left' => (int) $lastNewRow['left'],
                'available_stock' => (int) $lastNewRow['produce'] + (int) $lastNewRow['left'],
            ] : null,
            'recent_events' => $events,
            'latest_prediction' => null,
            'history' => array_map(static fn (array $row): array => [
                'date' => $row['data_date'],
                'actual' => $row['produce'],
                'prediction' => null,
                'source' => 'oracle',
            ], $historyRows),
            'plot_version' => (string) $plot['plot_version'],
            'baseline_model' => $baseline,
        ]);
    }

    if ($action === 'enqueue' || $action === 'drift_next') {
        $cursorIndex = null;
        if ($action === 'drift_next') {
            $sample = runPython(['action' => 'drift_sample']);
            $record = $sample['record'];
            $latest = $repository->latestNewStreamRecord() ?? $model['baseline_tail'];
            if ($latest !== null) {
                $record['data_date'] = (new DateTimeImmutable($latest['data_date']))->modify('+1 day')->format('Y-m-d');
                $availableStock = (int) $latest['produce'] + (int) $latest['left'];
                $record['sold'] = min((int) $record['sold'], $availableStock);
                $record['left'] = $availableStock - (int) $record['sold'];
            } else {
                $record['data_date'] = date('Y-m-d');
            }
            $cursorIndex = $sample['index'];
        } else {
            $record = validateDatabaseRecord($request['record'] ?? null);
            $latest = $repository->latestNewStreamRecord() ?? $model['baseline_tail'];
            if ($latest !== null) {
                $earliestDate = (new DateTimeImmutable($latest['data_date']))->modify('+1 day')->format('Y-m-d');
            } else {
                $earliestDate = date('Y-m-d');
            }
            if ($record['data_date'] < $earliestDate) {
                throw new InvalidArgumentException('New records must be dated after all existing Oracle rows.');
            }
        }
        $repository->validateDailyBalance($record, $model['baseline_tail']);
        $monitor = runPython(['action' => 'oracle_monitor', 'record' => $record]);
        $repository->enqueue($record);
        if ($cursorIndex !== null) {
            runPython(['action' => 'drift_ack', 'index' => $cursorIndex]);
        }
        $counts = $repository->counts();
        respond([
            'success' => true,
            'record' => $record,
            'monitor' => $monitor,
            'pending_rows' => $counts['pending_rows'],
            'triggered' => $monitor['triggered'],
        ]);
    }

    if ($action === 'process_next') {
        $record = $repository->nextPendingRecord();
        $archiveTail = $repository->latestProcessedRecord();
        $historyRows = $repository->latestChartRows();
        if ($record === null) {
            $promotionPayload = [
                'action' => 'candidate_promote',
                'archive_tail' => $archiveTail,
                'history_rows' => $historyRows,
            ];
            $promoted = runPython($promotionPayload);
            if ($promoted['needs_archive_rows'] ?? false) {
                $promotionPayload['archived_rows'] = $repository->processedRows();
                $promoted = runPython($promotionPayload);
            }
            respond([
                'success' => true,
                'complete' => true,
                'remaining' => 0,
                'model' => $promoted,
            ]);
        }
        $candidatePayload = [
            'action' => 'candidate_step',
            'archive_tail' => $archiveTail,
            'history_rows' => $historyRows,
            'current_row' => $record,
        ];
        $candidate = runPython($candidatePayload);
        if ($candidate['needs_archive_rows'] ?? false) {
            $candidatePayload['archived_rows'] = $repository->processedRows();
            $candidate = runPython($candidatePayload);
        }
        $repository->transferPendingToProcessed($record);
        $counts = $repository->counts();
        respond([
            'success' => true,
            'complete' => false,
            'record' => $record,
            'remaining' => $counts['pending_rows'],
            'candidate' => $candidate,
        ]);
    }

    respond(['success' => false, 'error' => 'Unsupported API action.'], 405);
} catch (InvalidArgumentException $error) {
    respond(['success' => false, 'error' => $error->getMessage()], 400);
} catch (Throwable $error) {
    error_log('INKLearn Oracle API failure: ' . $error->getMessage());
    respond(['success' => false, 'error' => $error->getMessage()], 500);
} finally {
    flock($lock, LOCK_UN);
    fclose($lock);
}
