-- ============================================================
-- Silver: SEC Company Master
-- ============================================================
-- Reads from bronze edgar.company_master_raw (S3 view over weekly
-- Parquet snapshots) and produces silver edgar_silver.company_master.
--
-- Partitioning: this silver is partitioned by processing_date, matching
-- bronze. The silver DAG generator scans bronze for distinct
-- processing_date values within the lookback window and runs this query
-- once per date, appending an "AND processing_date = toDate('...')"
-- filter automatically. Each run writes a fresh ORC partition.
-- Downstream (gold) must filter to max(processing_date) for "current
-- state of the world."
--
-- QUALIFY ROW_NUMBER is defence-in-depth -- the bronze fetcher writes
-- one row per CIK per partition, so duplicate CIKs within a single
-- processing_date should never occur. Keeping the dedup is cheap
-- insurance against future bronze drift (e.g. partial-retry double-writes).
-- ============================================================

SELECT
    -- Partition column (must come first so the generator's auto-inferred
    -- column order matches what ClickHouse expects from PARTITION BY).
    processing_date,

    -- Identity
    -- sec-ingestion's fetcher already pads to 10 digits, so this is
    -- belt-and-suspenders. Keeps silver as the single layer that
    -- enforces the canonical CIK form regardless of upstream changes.
    leftPad(trimBoth(COALESCE(cik, '')), 10, '0')            AS cik,
    nullIf(trimBoth(COALESCE(ticker, '')), '')               AS ticker,
    nullIf(trimBoth(COALESCE(name, '')), '')                 AS name,

    -- Classification (NULL for CIKs without a submissions document)
    nullIf(trimBoth(COALESCE(sic, '')), '')                  AS sic,
    nullIf(trimBoth(COALESCE(sic_description, '')), '')      AS sic_description,

    -- Derived: first 2 digits of SIC = "major group" (crosswalk join key).
    -- Guard NULL/empty sic explicitly so we don't emit phantom '00' values.
    CASE
        WHEN sic IS NULL OR sic = '' THEN NULL
        ELSE substring(sic, 1, 2)
    END                                                      AS sic_major_group,

    -- System columns
    now()                                                    AS _loaded_at,
    'edgar.company_master_raw'                               AS _source_table,
    ingested_at                                              AS _source_timestamp

FROM edgar.company_master_raw

WHERE cik IS NOT NULL
  AND cik != ''

QUALIFY ROW_NUMBER() OVER (
    PARTITION BY cik
    ORDER BY ingested_at DESC
) = 1
