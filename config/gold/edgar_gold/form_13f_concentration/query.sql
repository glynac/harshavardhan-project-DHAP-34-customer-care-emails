-- ============================================================
-- GOLD: 13F Portfolio Concentration
-- ============================================================
-- Description:
--   Asset class and market sector concentration per manager
--   per quarter. One row per (cik, report_period, dimension,
--   dimension_value) for flexible agent querying.
--
--   Dimensions emitted:
--     market_sector : from FIGI (Equity / Fixed Income / Commodity / Currency)
--     security_type : from FIGI (Common Stock / ETP / ADR / Mutual Fund etc.)
--
--   Note: GICS industry-level sectors are not available in the
--   current pipeline. When GICS enrichment lands, a new dimension
--   row will be inserted per (cik, period) — no schema change required.
--
-- Sources:
--   edgar_silver.form_13f_holdings
--   edgar_silver.form_13f_filings
--   edgar_gold.form_13f_position_weights   ← replaces form_13f_manager_aum
--
-- Refresh mode: FULL — amendments may revise any prior quarter.
--
-- Implementation note:
--   Uses ARRAY JOIN to fan each holding row into one row per
--   dimension. concentration_pct is SUM(position_weight_pct) per
--   bucket — weights already sum to 100% per manager so no AUM
--   denominator is needed. form_13f_manager_aum dependency removed.
--
-- ============================================================
-- Mathematical Formula (LaTeX):
--
--   \text{concentration\_pct}_{cik,\, period,\, dim,\, val}
--       = \sum_{i \in \text{bucket}} w_{i}
--
--   where w_{i} = \text{position\_weight\_pct from form\_13f\_position\_weights}
--   and bucket  = all positions for (cik, period) sharing dimension\_value
--
-- ============================================================

WITH latest_filings AS (
    SELECT
        cik,
        report_period,
        argMax(accession_no, filed_at) AS latest_accession_no
    FROM edgar_silver.form_13f_filings
    WHERE form_type IN ('13F-HR', '13F-HR/A')
    GROUP BY cik, report_period
),

holdings_long AS (
    -- Single pass through holdings joined with pre-computed weights.
    -- ARRAY JOIN fans each holding into one row per dimension.
    -- Nulls/blanks bucketed into 'Unknown' so they are never silently dropped.
    -- Explicit aliases prevent qualifier leakage under the new analyzer.
    SELECT
        h.cik               AS cik,
        h.manager_name      AS manager_name,
        h.report_period     AS report_period,
        h.value_usd         AS value_usd,
        -- position_weight_pct from Gold — no AUM recomputation needed
        COALESCE(pw.position_weight_pct, 0.0) AS position_weight_pct,
        dim.1               AS dimension,
        dim.2               AS dimension_value
    FROM edgar_silver.form_13f_holdings h
    INNER JOIN latest_filings lf
        ON  h.cik           = lf.cik
        AND h.report_period = lf.report_period
        AND h.accession_no  = lf.latest_accession_no
    -- Join pre-computed weights — same (cik, cusip, report_period) key
    LEFT JOIN edgar_gold.form_13f_position_weights pw
        ON  pw.cik          = h.cik
        AND pw.report_period = h.report_period
        AND pw.cusip         = h.cusip
    ARRAY JOIN [
        ('market_sector', COALESCE(nullIf(trim(h.market_sector), ''), 'Unknown')),
        ('security_type', COALESCE(nullIf(trim(h.security_type), ''), 'Unknown'))
    ] AS dim
    WHERE h.value_usd > 0
)

SELECT *
FROM (
    SELECT
        cik,
        any(manager_name)                           AS manager_name,
        report_period,
        dimension,
        dimension_value,

        CAST(SUM(value_usd) AS Int64)               AS total_value_usd,
        toUInt32(COUNT())                           AS position_count,

        -- concentration_pct = sum of pre-computed weights in this bucket
        -- weights sum to 100 per (cik, report_period) so this is exact
        round(SUM(position_weight_pct), 6)          AS concentration_pct,

        now()                                       AS _computed_at,
        '{{ ds }}'                                  AS _execution_date

    FROM holdings_long

    -- GROUP BY natural key only. manager_name resolved via any() — it is
    -- functionally determined by cik post amendment-resolution.
    GROUP BY cik, report_period, dimension, dimension_value
)
-- Terminal dedup: defense-in-depth against any duplicate that slipped past
-- the GROUP BY.
QUALIFY ROW_NUMBER() OVER (
    PARTITION BY cik, report_period, dimension, dimension_value
    ORDER BY _computed_at DESC
) = 1
