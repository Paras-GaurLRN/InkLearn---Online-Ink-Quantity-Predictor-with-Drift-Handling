<?php
declare(strict_types=1);

require_once __DIR__ . '/../../config.php';

final class OracleProductionRepository
{
    private const TABLE_RECORD = 'record';
    private const TABLE_PENDING = 'temp';
    private const TABLE_PROCESSED = 'added';
    private const COLUMNS = [
        'data_date',
        'price',
        'sold',
        'left',
        'profit',
        'special_occasion',
        'produce',
    ];

    private mixed $connection;

    public function __construct()
    {
        if (!extension_loaded('oci8')) {
            throw new RuntimeException('The PHP OCI8 extension is not enabled for Apache.');
        }

        $username = getenv('INKLEARN_DB_USERNAME') ?: (defined('INKLEARN_DB_USERNAME') ? INKLEARN_DB_USERNAME : 'inkolearn');
        $password = getenv('INKLEARN_DB_PASSWORD') ?: (defined('INKLEARN_DB_PASSWORD') ? INKLEARN_DB_PASSWORD : '');
        $connectString = getenv('INKLEARN_DB_CONNECT_STRING') ?: (defined('INKLEARN_DB_CONNECT_STRING') ? INKLEARN_DB_CONNECT_STRING : '//127.0.0.1:1521/XE');
        if ($password === false || $password === '') {
            throw new RuntimeException('Set INKLEARN_DB_PASSWORD in the Apache environment.');
        }

        $connection = @oci_connect($username, $password, $connectString, 'AL32UTF8');
        if ($connection === false) {
            $error = oci_error();
            throw new RuntimeException('Oracle connection failed: ' . ($error['message'] ?? 'unknown OCI8 error'));
        }
        $this->connection = $connection;
    }

    public function __destruct()
    {
        if (is_resource($this->connection)) {
            oci_close($this->connection);
        }
    }

    public function counts(): array
    {
        return [
            'pending_rows' => $this->countRows(self::TABLE_PENDING),
            'processed_rows' => $this->countRows(self::TABLE_PROCESSED),
        ];
    }

    public function baselineRows(): array
    {
        return $this->fetchRows(
            'SELECT ' . $this->selectColumns() . ' FROM ' . self::TABLE_RECORD . ' ORDER BY data_date'
        );
    }

    public function pendingRows(): array
    {
        return $this->fetchRows(
            'SELECT ' . $this->selectColumns() . ' FROM ' . self::TABLE_PENDING . ' ORDER BY data_date'
        );
    }

    public function latestChartRows(int $limit = 20): array
    {
        $limit = max(1, min(100, $limit));
        $sql = 'SELECT * FROM (SELECT ' . $this->selectColumns() . ' FROM ' . self::TABLE_PROCESSED .
            ' ORDER BY data_date DESC) WHERE ROWNUM <= ' . $limit . ' ORDER BY data_date';
        return $this->fetchRows($sql);
    }

    public function processedRows(): array
    {
        return $this->fetchRows(
            'SELECT ' . $this->selectColumns() . ' FROM ' . self::TABLE_PROCESSED . ' ORDER BY data_date'
        );
    }

    public function latestProcessedRows(int $limit = 8): array
    {
        $limit = max(1, min(100, $limit));
        return $this->fetchRows(
            'SELECT * FROM (SELECT ' . $this->selectColumns() . ' FROM ' . self::TABLE_PROCESSED .
            ' ORDER BY data_date DESC) WHERE ROWNUM <= ' . $limit . ' ORDER BY data_date DESC'
        );
    }

    public function latestProcessedRecord(): ?array
    {
        $rows = $this->latestProcessedRows(1);
        return $rows[0] ?? null;
    }

    public function nextPendingRecord(): ?array
    {
        $rows = $this->fetchRows(
            'SELECT ' . $this->selectColumns() . ' FROM ' . self::TABLE_PENDING .
            ' WHERE data_date = (SELECT MIN(data_date) FROM ' . self::TABLE_PENDING . ')'
        );
        return $rows[0] ?? null;
    }

    public function nextAvailableDate(): string
    {
        $statement = $this->execute(
            'SELECT TO_CHAR(MAX(data_date) + 1, \'YYYY-MM-DD\') AS next_date ' .
            'FROM (SELECT data_date FROM ' . self::TABLE_PENDING .
            ' UNION ALL SELECT data_date FROM ' . self::TABLE_PROCESSED .
            ' UNION ALL SELECT data_date FROM ' . self::TABLE_RECORD . ')'
        );
        $row = oci_fetch_assoc($statement);
        oci_free_statement($statement);
        if (is_array($row) && isset($row['NEXT_DATE']) && $row['NEXT_DATE'] !== null) {
            return $row['NEXT_DATE'];
        }
        return '';
    }

    public function enqueue(array $record): void
    {
        $this->insert(self::TABLE_PENDING, $record);
    }

    public function latestNewStreamRecord(): ?array
    {
        $rows = $this->fetchRows(
            'SELECT * FROM (SELECT ' . $this->selectColumns() . ' FROM (' .
            'SELECT data_date, price, sold, "LEFT", profit, special_occasion, produce FROM ' . self::TABLE_PENDING .
            ' UNION ALL SELECT data_date, price, sold, "LEFT", profit, special_occasion, produce FROM ' . self::TABLE_PROCESSED .
            ') ORDER BY data_date DESC) WHERE ROWNUM = 1'
        );
        return $rows[0] ?? null;
    }

    public function validateDailyBalance(array $record, ?array $baselineTail = null): void
    {
        $statement = $this->execute(
            'SELECT * FROM (SELECT ' . $this->selectColumns() . ' FROM (' .
            'SELECT data_date, price, sold, "LEFT", profit, special_occasion, produce FROM ' . self::TABLE_PENDING .
            ' UNION ALL SELECT data_date, price, sold, "LEFT", profit, special_occasion, produce FROM ' . self::TABLE_PROCESSED .
            ') WHERE data_date < TO_DATE(:data_date, \'YYYY-MM-DD\') ORDER BY data_date DESC) WHERE ROWNUM = 1',
            ['data_date' => $record['data_date']]
        );
        $previousRaw = oci_fetch_assoc($statement);
        oci_free_statement($statement);
        if ($previousRaw === false) {
            if ($baselineTail === null) {
                return;
            }
            $previous = $baselineTail;
        } else {
            $previous = [
                'data_date' => $previousRaw['DATA_DATE'],
                'produce' => (int) $previousRaw['PRODUCE'],
                'left' => (int) $previousRaw['LEFT'],
            ];
        }

        $previousDate = DateTimeImmutable::createFromFormat('!Y-m-d', $previous['data_date']);
        $currentDate = DateTimeImmutable::createFromFormat('!Y-m-d', $record['data_date']);
        if (!$previousDate || !$currentDate || $currentDate->diff($previousDate)->days !== 1) {
            return;
        }
        $expected = (int) $previous['produce'] + (int) $previous['left'];
        $actual = (int) $record['sold'] + (int) $record['left'];
        if ($actual !== $expected) {
            throw new InvalidArgumentException(
                'Daily inventory balance failed for consecutive dates: today sold + left must equal yesterday produce + left.'
            );
        }
    }

    public function transferPendingToProcessed(array $record): void
    {
        $date = $record['data_date'];
        $this->begin();
        try {
            $this->insert(self::TABLE_PROCESSED, $record, false);
            $statement = $this->execute(
                'DELETE FROM ' . self::TABLE_PENDING . ' WHERE data_date = TO_DATE(:data_date, \'YYYY-MM-DD\')',
                ['data_date' => $date],
                false
            );
            $deleted = oci_num_rows($statement);
            oci_free_statement($statement);
            if ($deleted !== 1) {
                throw new RuntimeException('Pending row changed before it could be archived.');
            }
            $this->commit();
        } catch (Throwable $error) {
            $this->rollback();
            throw $error;
        }
    }

    private function countRows(string $table): int
    {
        $statement = $this->execute('SELECT COUNT(*) AS row_count FROM ' . $table);
        $row = oci_fetch_assoc($statement);
        oci_free_statement($statement);
        if (!is_array($row) || !isset($row['ROW_COUNT'])) {
            throw new RuntimeException('Oracle did not return a row count.');
        }
        return (int) $row['ROW_COUNT'];
    }

    private function selectColumns(): string
    {
        return 'TO_CHAR(data_date, \'YYYY-MM-DD\') AS data_date, price, sold, "LEFT" AS "LEFT", ' .
            'profit, special_occasion, produce';
    }

    private function fetchRows(string $sql): array
    {
        $statement = $this->execute($sql);
        $rows = [];
        while (($row = oci_fetch_assoc($statement)) !== false) {
            $rows[] = [
                'data_date' => $row['DATA_DATE'],
                'price' => (float) $row['PRICE'],
                'sold' => (int) $row['SOLD'],
                'left' => (int) $row['LEFT'],
                'profit' => (float) $row['PROFIT'],
                'special_occasion' => (int) $row['SPECIAL_OCCASION'],
                'produce' => (int) $row['PRODUCE'],
            ];
        }
        oci_free_statement($statement);
        return $rows;
    }

    private function insert(string $table, array $record, bool $autoCommit = true): void
    {
        $values = $record;
        $values['data_date'] = $record['data_date'];
        $columns = implode(', ', array_map(
            static fn (string $column): string => $column === 'left' ? '"LEFT"' : $column,
            self::COLUMNS
        ));
        $parameters = [
            'TO_DATE(:data_date, \'YYYY-MM-DD\')',
            ':price',
            ':sold',
            ':left',
            ':profit',
            ':special_occasion',
            ':produce',
        ];
        $sql = 'INSERT INTO ' . $table . ' (' . $columns . ') VALUES (' . implode(', ', $parameters) . ')';
        $statement = oci_parse($this->connection, $sql);
        if ($statement === false) {
            $this->throwOciError();
        }
        $bindings = [
            'data_date' => $values['data_date'],
            'price' => $values['price'],
            'sold' => $values['sold'],
            'left' => $values['left'],
            'profit' => $values['profit'],
            'special_occasion' => $values['special_occasion'],
            'produce' => $values['produce'],
        ];
        foreach ($bindings as $name => &$value) {
            if (!oci_bind_by_name($statement, ':' . $name, $value)) {
                oci_free_statement($statement);
                $this->throwOciError();
            }
        }
        unset($value);
        if (!oci_execute($statement, $autoCommit ? OCI_COMMIT_ON_SUCCESS : OCI_NO_AUTO_COMMIT)) {
            $error = oci_error($statement);
            oci_free_statement($statement);
            throw new RuntimeException('Oracle insert failed: ' . ($error['message'] ?? 'unknown OCI8 error'));
        }
        oci_free_statement($statement);
    }

    private function begin(): void
    {
        $this->execute('SAVEPOINT inko_row_move', [], false);
    }

    private function commit(): void
    {
        if (!oci_commit($this->connection)) {
            $this->throwOciError();
        }
    }

    private function rollback(): void
    {
        oci_rollback($this->connection);
    }

    private function execute(string $sql, array $bindings = [], bool $autoCommit = true)
    {
        $statement = oci_parse($this->connection, $sql);
        if ($statement === false) {
            $this->throwOciError();
        }
        foreach ($bindings as $name => &$value) {
            if (!oci_bind_by_name($statement, ':' . $name, $value)) {
                oci_free_statement($statement);
                $this->throwOciError();
            }
        }
        unset($value);
        if (!oci_execute($statement, $autoCommit ? OCI_COMMIT_ON_SUCCESS : OCI_NO_AUTO_COMMIT)) {
            $error = oci_error($statement);
            oci_free_statement($statement);
            throw new RuntimeException('Oracle query failed: ' . ($error['message'] ?? 'unknown OCI8 error'));
        }
        return $statement;
    }

    private function throwOciError(): never
    {
        $error = oci_error($this->connection);
        throw new RuntimeException('Oracle operation failed: ' . ($error['message'] ?? 'unknown OCI8 error'));
    }
}
