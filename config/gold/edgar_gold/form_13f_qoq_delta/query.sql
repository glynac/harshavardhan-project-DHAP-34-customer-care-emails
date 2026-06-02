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
    LEFT JOIN enriched_holdings prev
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
    LEFT ANTI JOIN enriched_holdings curr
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
    join_algorithm = 'grace_hash',
    max_bytes_in_join = 17179869184,    -- 16 GiB per join
    max_memory_usage = 34359738368,     -- 32 GiB query budget (effectively capped by the
                                        -- ClickHouse server's lower total memory limit)

    -- Spill sort + GROUP BY intermediates to disk when the accumulator exceeds
    -- 1 GiB. The ClickHouse server's total memory cap is currently ~4.5 GiB,
    -- well below this query's working set during MergingSortedTransform on:
    --   - the terminal QUALIFY ROW_NUMBER() window  (line ~190)
    --   - the lagInFrame in the cik_periods CTE     (line ~89)
    --   - the UNION ALL merge of continuing_and_new + exited
    --   - the GROUP BY cik, report_period in latest_filings CTE
    -- Without external spilling the query OOMs the whole server (observed:
    -- "memory limit exceeded: would use 4.39 GiB" during MergingSortedTransform).
    --
    -- Trade-off: spilling adds disk I/O so the query is slower, but it
    -- completes on current infra without OOMing other concurrent queries.
    -- Stopgap until either:
    --   (a) the query is rewritten to incremental materialization (compute one
    --       quarter's delta per run instead of recomputing full history), or
    --   (b) ClickHouse memory is scaled vertically.
    max_bytes_before_external_sort = 1073741824,        -- 1 GiB
    max_bytes_before_external_group_by = 1073741824     -- 1 GiB