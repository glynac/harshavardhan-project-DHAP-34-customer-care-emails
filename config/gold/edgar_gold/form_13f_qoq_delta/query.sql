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

latest_holdings AS (
    -- Amendment-resolved holdings: one row per (cik, cusip, report_period).
    -- Explicit aliases prevent inner qualifier (h.) from leaking through to
    -- outer CTEs under the new analyzer.
    SELECT
        h.cik           AS cik,
        h.manager_name  AS manager_name,
        h.report_period AS report_period,
        h.cusip         AS cusip,
        h.issuer        AS issuer,
        h.ticker        AS ticker,
        h.value_usd     AS value_usd,
        h.shares        AS shares
    FROM edgar_silver.form_13f_holdings h
    INNER JOIN latest_filings lf
        ON  h.cik           = lf.cik
        AND h.report_period = lf.report_period
        AND h.accession_no  = lf.latest_accession_no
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
        SELECT DISTINCT cik, report_period FROM latest_holdings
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

        -- Weight enrichment from form_13f_position_weights
        COALESCE(pw_curr.position_weight_pct, 0.0)              AS position_weight_pct,
        pw_prev.position_weight_pct                             AS prev_position_weight_pct,
        round(
            COALESCE(pw_curr.position_weight_pct, 0.0)
            - COALESCE(pw_prev.position_weight_pct, 0.0),
            6
        )                                                       AS weight_delta,

        now()                                                   AS _computed_at,
        '{{ ds }}'                                              AS _execution_date

    FROM latest_holdings curr
    INNER JOIN cik_periods cp
        ON  curr.cik           = cp.cik
        AND curr.report_period = cp.report_period
    LEFT JOIN latest_holdings prev
        ON  prev.cik           = curr.cik
        AND prev.cusip         = curr.cusip
        AND prev.report_period = cp.prev_period
    -- Current quarter weight
    LEFT JOIN edgar_gold.form_13f_position_weights pw_curr
        ON  pw_curr.cik          = curr.cik
        AND pw_curr.report_period = curr.report_period
        AND pw_curr.cusip         = curr.cusip
    -- Prior quarter weight
    LEFT JOIN edgar_gold.form_13f_position_weights pw_prev
        ON  pw_prev.cik          = curr.cik
        AND pw_prev.report_period = cp.prev_period
        AND pw_prev.cusip         = curr.cusip
),

-- ── Case 3: exited (in prev quarter, absent in current) ──────────────────────
-- Implemented as LEFT JOIN ... WHERE curr.cik IS NULL (anti-join idiom).
-- cp.prev_period is non-NULL on the joined row, so first-observed quarters
-- are naturally excluded.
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

        -- Exited position: current weight is 0, prev weight from prior quarter
        toFloat64(0.0)                                          AS position_weight_pct,
        pw_prev.position_weight_pct                             AS prev_position_weight_pct,
        round(0.0 - COALESCE(pw_prev.position_weight_pct, 0.0), 6)
                                                                AS weight_delta,

        now()                                                   AS _computed_at,
        '{{ ds }}'                                              AS _execution_date

    FROM latest_holdings prev
    INNER JOIN cik_periods cp
        ON  prev.cik           = cp.cik
        AND prev.report_period = cp.prev_period
    LEFT JOIN latest_holdings curr
        ON  curr.cik           = prev.cik
        AND curr.cusip         = prev.cusip
        AND curr.report_period = cp.report_period
    -- Prior quarter weight only — position no longer exists in current
    LEFT JOIN edgar_gold.form_13f_position_weights pw_prev
        ON  pw_prev.cik          = prev.cik
        AND pw_prev.report_period = cp.prev_period
        AND pw_prev.cusip         = prev.cusip
    WHERE curr.cik IS NULL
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