-- ============================================================
-- GOLD: 13F Quarter-over-Quarter Delta
-- ============================================================
-- Description:
--   Position-level delta between each quarter and its
--   immediately preceding quarter for the same manager.
--   Three cases produced:
--     1. Continuing : both periods exist — diff value and shares
--     2. New        : exists in current period, not in prior
--     3. Exited     : exists in prior period, not in current
--
--   Amendment-aware: resolves to latest accession per
--   (cik, report_period) before diffing.
--
-- Sources:
--   edgar_silver.form_13f_holdings
--   edgar_silver.form_13f_filings
--   edgar_gold.form_13f_position_weights   ← new dependency
--
-- Refresh mode: FULL — full history required for the per-manager
--   lag window function that links consecutive periods.
--
-- ============================================================
-- Mathematical Formulas (LaTeX):
--
--   \Delta\text{value}_{cik,\,cusip}
--       = \text{value\_usd}_{t} - \text{value\_usd}_{t-1}
--
--   \Delta\text{shares}_{cik,\,cusip}
--       = \text{shares}_{t} - \text{shares}_{t-1}
--
--   \Delta w_{cik,\,cusip}
--       = w_{t} - w_{t-1}
--
--   is\_new    = \mathbf{1}\bigl[\text{value\_usd}_{t-1} \text{ is NULL}\bigr]
--   is\_exited = \mathbf{1}\bigl[\text{value\_usd}_{t} \text{ is NULL}\bigr]
--
--   t-1 = the immediately preceding report_period for this cik,
--         determined per-manager via lagInFrame(report_period).
--
-- ============================================================

WITH latest_filings AS (
    -- Resolve amendment chain per (cik, report_period)
    SELECT
        cik,
        report_period,
        argMax(accession_no, filed_at) AS latest_accession_no
    FROM edgar_silver.form_13f_filings
    WHERE form_type IN ('13F-HR', '13F-HR/A')
    GROUP BY cik, report_period
),

-- Pre-enriched holdings: amendment-resolved + position_weight pre-joined ONCE.
-- This is the key memory optimization vs the previous version, which joined
-- form_13f_position_weights TWICE per branch (4 hash tables total). Now it's
-- joined once and reused via this CTE.
enriched_holdings AS (
    SELECT
        h.cik           AS cik,
        h.manager_name  AS manager_name,
        h.report_period AS report_period,
        h.cusip         AS cusip,
        h.issuer        AS issuer,
        h.ticker        AS ticker,
        h.value_usd     AS value_usd,
        h.shares        AS shares,
        COALESCE(pw.position_weight_pct, 0.0) AS position_weight_pct
    FROM edgar_silver.form_13f_holdings h
    INNER JOIN latest_filings lf
        ON  h.cik           = lf.cik
        AND h.report_period = lf.report_period
        AND h.accession_no  = lf.latest_accession_no
    LEFT JOIN edgar_gold.form_13f_position_weights pw
        ON  pw.cik           = h.cik
        AND pw.report_period = h.report_period
        AND pw.cusip         = h.cusip
    WHERE h.value_usd > 0
      AND h.cusip IS NOT NULL
      AND h.cusip != ''
),

-- Slim projection used ONLY on the right side of the continuing_and_new
-- LEFT JOIN. The prev row contributes value_usd, shares, position_weight_pct
-- (for the delta math) — issuer/ticker/manager_name come from curr. Stripping
-- those string columns roughly halves the right-side hash table built during
-- FillingRightJoinSide, which is where the OOM was happening.
prev_lookup AS (
    SELECT
        cik,
        cusip,
        report_period,
        value_usd,
        shares,
        position_weight_pct
    FROM enriched_holdings
),

-- Key-only projection for the exited LEFT ANTI JOIN. We only need to test
-- existence of (cik, cusip, report_period) in the current period; the full
-- wide row of curr would just bloat the hash table for nothing.
curr_keys AS (
    SELECT cik, cusip, report_period FROM enriched_holdings
),

cik_periods AS (
    -- For each manager, link each quarter to its immediately preceding one.
    -- prev_period = NULL for the first observed quarter per manager.
    SELECT
        cik,
        report_period,
        lagInFrame(toNullable(report_period), 1, NULL)
            OVER (PARTITION BY cik ORDER BY report_period) AS prev_period
    FROM (
        SELECT DISTINCT cik, report_period FROM enriched_holdings
    )
),

-- ── Cases 1 & 2: continuing + new (driven by current-period rows) ────────────
continuing_and_new AS (
    SELECT
        curr.cik                                                AS cik,
        curr.manager_name                                       AS manager_name,
        curr.report_period                                      AS report_period,
        cp.prev_period                                          AS prev_period,
        curr.cusip                                              AS cusip,
        curr.issuer                                             AS issuer,
        curr.ticker                                             AS ticker,

        toInt64(curr.value_usd)                                 AS value_usd_current,
        prev.value_usd                                          AS value_usd_prev,
        toInt64(curr.value_usd - COALESCE(prev.value_usd, 0))   AS value_delta,

        toInt64(curr.shares)                                    AS shares_current,
        prev.shares                                             AS shares_prev,
        toInt64(curr.shares - COALESCE(prev.shares, 0))         AS shares_delta,

        toUInt8(prev.value_usd IS NULL)                         AS is_new,
        toUInt8(0)                                              AS is_exited,

        -- Weights come directly from the pre-enriched CTE — no extra join needed
        curr.position_weight_pct                                AS position_weight_pct,
        prev.position_weight_pct                                AS prev_position_weight_pct,
        round(
            curr.position_weight_pct - COALESCE(prev.position_weight_pct, 0.0),
            6
        )                                                       AS weight_delta,

        now()                                                   AS _computed_at,
        '{{ ds }}'                                              AS _execution_date

    FROM enriched_holdings curr
    INNER JOIN cik_periods cp
        ON  curr.cik           = cp.cik
        AND curr.report_period = cp.report_period
    -- prev_lookup is a column-pruned projection of enriched_holdings —
    -- string columns dropped so the right-side hash table is ~half the size.
    LEFT JOIN prev_lookup prev
        ON  prev.cik           = curr.cik
        AND prev.cusip         = curr.cusip
        AND prev.report_period = cp.prev_period
),

-- ── Case 3: exited (in prev quarter, absent in current) ──────────────────────
-- LEFT ANTI JOIN short-circuits on first match — more memory-efficient than
-- LEFT JOIN + WHERE IS NULL because the matched rows are dropped immediately
-- rather than materialized and then filtered.
exited AS (
    SELECT
        prev.cik                                                AS cik,
        prev.manager_name                                       AS manager_name,
        cp.report_period                                        AS report_period,
        cp.prev_period                                          AS prev_period,
        prev.cusip                                              AS cusip,
        prev.issuer                                             AS issuer,
        prev.ticker                                             AS ticker,

        toInt64(0)                                              AS value_usd_current,
        prev.value_usd                                          AS value_usd_prev,
        toInt64(-prev.value_usd)                                AS value_delta,

        toInt64(0)                                              AS shares_current,
        prev.shares                                             AS shares_prev,
        toInt64(-prev.shares)                                   AS shares_delta,

        toUInt8(0)                                              AS is_new,
        toUInt8(1)                                              AS is_exited,

        toFloat64(0.0)                                          AS position_weight_pct,
        prev.position_weight_pct                                AS prev_position_weight_pct,
        round(0.0 - prev.position_weight_pct, 6)                AS weight_delta,

        now()                                                   AS _computed_at,
        '{{ ds }}'                                              AS _execution_date

    FROM enriched_holdings prev
    INNER JOIN cik_periods cp
        ON  prev.cik           = cp.cik
        AND prev.report_period = cp.prev_period
    -- curr_keys is a (cik, cusip, report_period)-only projection. The ANTI
    -- JOIN only tests existence, so dropping the wide payload columns shrinks
    -- the right-side hash table dramatically.
    LEFT ANTI JOIN curr_keys curr
        ON  curr.cik           = prev.cik
        AND curr.cusip         = prev.cusip
        AND curr.report_period = cp.report_period
)

-- Terminal dedup over the union: defense-in-depth ensures the natural key
-- (cik, report_period, cusip, is_exited) is unique even if the two branches
-- accidentally overlap (e.g. a position appearing in both due to a join bug).
SELECT *
FROM (
    SELECT * FROM continuing_and_new
    UNION ALL
    SELECT * FROM exited
)
QUALIFY ROW_NUMBER() OVER (
    PARTITION BY cik, report_period, cusip, is_exited
    ORDER BY _computed_at DESC
) = 1
SETTINGS
    -- grace_hash spills hash tables to disk when memory pressure rises,
    -- preventing OOM at the cost of some I/O. Safer than parallel_hash for
    -- large self-joins on multi-quarter histories.
    --
    -- IMPORTANT: max_bytes_in_join MUST be lower than the ClickHouse server's
    -- total memory cap (4.5 GiB here). Earlier this was set to 16 GiB — far
    -- above the server cap — so grace_hash never spilled before the server
    -- OvercommitTracker killed the query at 4.5 GiB during FillingRightJoinSide.
    -- 1 GiB triggers spill well before pressure.
    join_algorithm = 'grace_hash',
    max_bytes_in_join = 1073741824,             -- 1 GiB → spill before 4.5 GiB server cap
    grace_hash_join_initial_buckets = 32,       -- more buckets = smaller per-bucket footprint
    max_memory_usage = 34359738368,             -- 32 GiB query budget (effectively capped by the
                                                -- ClickHouse server's lower total memory limit)

    -- ── Round 1 stopgap (kept): spill sort + GROUP BY intermediates to disk ─
    -- ``max_bytes_before_external_sort`` controls the SORT phase, paging the
    -- accumulator to temp files when it exceeds 1 GiB. This part works.
    --
    -- WHAT IT DOESN'T FIX: the final MERGE phase of ``MergingSortedTransform``
    -- (merging all spilled temp files into the final sorted output) happens
    -- in memory regardless of these settings. With the server total memory
    -- cap at ~4.5 GiB, the merge phase still OOMs even after sort spilling.
    -- See the Round 2 settings below for that.
    --
    -- Kept here because spilling the sort phase still reduces overall
    -- pressure and is harmless — just insufficient on its own.
    max_bytes_before_external_sort = 1073741824,        -- 1 GiB
    max_bytes_before_external_group_by = 1073741824,    -- 1 GiB

    -- ── Round 2 stopgap: reduce parallelism + block sizes ──────────────────
    -- The OOM observed AFTER Round 1 was deep inside
    -- ``MergingSortedAlgorithm::insertRows`` during the INSERT pipeline's
    -- own sort+merge before writing to the ReplacingMergeTree. That merge
    -- can't spill, so the only knob is "make it use less memory at once":
    --
    --   - max_insert_threads = 1 : single-threaded INSERT pipeline (was N)
    --   - max_threads = 2        : cap overall query parallelism
    --   - max_block_size = 8192  : 8x smaller than default 65536, so each
    --                              merge step holds 8x less data at a time
    --   - min_insert_block_size_* = 0 : disable block squashing -- don't
    --                              accumulate small blocks into bigger ones
    --                              before INSERT
    --
    -- Trade-off: substantially slower (estimated 3-10x). The 2-hour
    -- execution_timeout in dag.yaml has headroom for this.
    --
    -- Honest note: if this still OOMs after Round 2, the query is
    -- structurally too large for this infra and settings won't save it.
    -- Next step then is one of:
    --   (a) rewrite to incremental materialization (compute one quarter's
    --       delta per run instead of recomputing full history every time)
    --   (b) scale ClickHouse memory vertically
    max_insert_threads = 1,
    max_threads = 2,
    max_block_size = 8192,
    min_insert_block_size_rows = 0,
    min_insert_block_size_bytes = 0