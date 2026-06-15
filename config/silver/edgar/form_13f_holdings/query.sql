-- ============================================================
-- SILVER: form_13f_holdings — amendment/re-ingestion dedup
-- ============================================================
-- Memory-optimized rewrite of the prior QUALIFY ROW_NUMBER() approach.
--
-- Why the rewrite:
--   The DAG generator appends `AND report_period = toDate(...)` to the
--   last clause of this query. With QUALIFY as the last clause, the
--   append attached to the QUALIFY expression — so the window function
--   had to globally sort ALL ~6.8M raw rows before the partition filter
--   was applied. MergeSortingTransform blew the 4.5 GiB memory budget.
--
--   This rewrite:
--     1. Replaces QUALIFY ROW_NUMBER() with GROUP BY + argMax(tuple(...))
--        → streaming aggregation, no global sort, bounded memory
--     2. Ends with WHERE 1=1 (outer filter on the dedup CTE) so the
--        generator's appended condition becomes a WHERE that ClickHouse
--        pushes through the CTE to the inner GROUP BY → pre-scan WHERE
--        on bronze (report_period is a GROUP BY key) → real partition
--        pruning at scan time.
--
-- Semantic equivalence:
--   argMax(tuple(col_a, col_b, ...), ingested_at) returns the tuple
--   from ONE row — the row with the max ingested_at. Unpacking the
--   tuple guarantees all columns come from the same physical row.
--   This produces the same result as "the latest row per natural key"
--   which is what QUALIFY ROW_NUMBER did.
-- ============================================================

WITH dedup AS (
    SELECT
        -- Natural-key columns. Aliases are PREFIXED (k_) so they don't shadow
        -- raw column names — ClickHouse 26.x's new analyzer can't resolve
        -- GROUP BY expressions like `trim(accession_no)` when the SELECT also
        -- aliases its result as `accession_no` (circular reference).
        report_period,
        trim(COALESCE(accession_no, '')) AS k_accession_no,
        -- Canonical SEC CIK is 10-digit zero-padded ("0001067983", not
        -- "1067983"). Historical bronze partitions written by earlier
        -- parser versions stored the unpadded form; sec-ingestion has
        -- since been fixed to preserve padding end-to-end, but silver
        -- enforces the canonical form defensively across both old + new
        -- bronze data. Same pattern as sic_major_group leftPad on
        -- company_master. leftPad is a no-op when input is already
        -- >= 10 chars.
        leftPad(trim(COALESCE(cik, '')), 10, '0') AS k_cik,
        cusip,
        put_call,

        -- All non-key columns packed into ONE tuple selected atomically by ingested_at.
        -- argMax(tuple(...), ingested_at) picks the tuple from the row with the
        -- max ingested_at — equivalent to picking that whole row.
        argMax(
            tuple(
                trim(COALESCE(manager_name, '')),     -- .1
                trim(COALESCE(form_type, '')),        -- .2
                COALESCE(is_amendment, false),        -- .3
                amendment_no,                         -- .4
                filed_at,                             -- .5
                amends_accession,                     -- .6
                trim(COALESCE(issuer, '')),           -- .7
                ticker,                               -- .8
                share_class,                          -- .9
                value_usd,                            -- .10
                shares,                               -- .11
                holding_type,                         -- .12
                investment_discretion,                -- .13
                voting_sole,                          -- .14
                voting_shared,                        -- .15
                voting_none,                          -- .16
                figi,                                 -- .17
                composite_figi,                       -- .18
                share_class_figi,                     -- .19
                figi_name,                            -- .20
                figi_ticker,                          -- .21
                figi_exch_code,                       -- .22
                security_type,                        -- .23
                security_type2,                       -- .24
                market_sector,                        -- .25
                security_description,                 -- .26
                ingested_at                           -- .27
            ),
            ingested_at
        ) AS row_tuple

    FROM edgar.form_13f_holdings_raw
    WHERE accession_no IS NOT NULL
      AND accession_no != ''
      AND cik IS NOT NULL
      AND cik != ''
    GROUP BY
        report_period,
        trim(COALESCE(accession_no, '')),
        -- Match the SELECT-list leftPad so dedup keys agree on the
        -- canonical CIK form (otherwise rows with cik='1067983' from
        -- old bronze and cik='0001067983' from new bronze would group
        -- separately even though they represent the same manager).
        leftPad(trim(COALESCE(cik, '')), 10, '0'),
        cusip,
        put_call
)

SELECT
    -- Rename non-shadowed inner aliases back to the schema column names.
    k_accession_no AS accession_no,
    k_cik          AS cik,
    row_tuple.1    AS manager_name,
    report_period,
    row_tuple.2    AS form_type,
    row_tuple.3    AS is_amendment,
    row_tuple.4    AS amendment_no,
    row_tuple.5    AS filed_at,
    row_tuple.6    AS amends_accession,
    cusip,
    row_tuple.7    AS issuer,
    row_tuple.8    AS ticker,
    row_tuple.9    AS share_class,
    row_tuple.10   AS value_usd,
    row_tuple.11   AS shares,
    row_tuple.12   AS holding_type,
    put_call,
    row_tuple.13   AS investment_discretion,
    row_tuple.14   AS voting_sole,
    row_tuple.15   AS voting_shared,
    row_tuple.16   AS voting_none,
    row_tuple.17   AS figi,
    row_tuple.18   AS composite_figi,
    row_tuple.19   AS share_class_figi,
    row_tuple.20   AS figi_name,
    row_tuple.21   AS figi_ticker,
    row_tuple.22   AS figi_exch_code,
    row_tuple.23   AS security_type,
    row_tuple.24   AS security_type2,
    row_tuple.25   AS market_sector,
    row_tuple.26   AS security_description,
    row_tuple.27   AS ingested_at,
    now()                          AS _loaded_at,
    'edgar.form_13f_holdings_raw'  AS _source_table,
    row_tuple.27                   AS _source_timestamp
FROM dedup
-- WHERE 1=1 is the anchor for the DAG generator's appended partition filter.
-- At runtime the generator appends ` AND report_period = toDate('YYYY-MM-DD')`,
-- producing `WHERE 1=1 AND report_period = toDate(...)`. ClickHouse pushes that
-- through the CTE to the inner GROUP BY → pre-scan WHERE on bronze (because
-- report_period is a GROUP BY key) → real partition pruning.
WHERE 1=1
