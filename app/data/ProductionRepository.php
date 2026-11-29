<?php
declare(strict_types=1);

/**
 * Storage boundary for future Oracle integration.
 *
 * Implementations should use OCI8 or PDO_OCI, supplied and configured
 * separately. This contract deliberately contains no SQL or assumed schema.
 */
interface ProductionRepository
{
    /** Return at most the newest twenty production records in chronological order. */
    public function latestProductionHistory(): array;

    /** Persist a prediction and its input record, returning the saved record identifier. */
    public function savePrediction(array $prediction): string;
}
