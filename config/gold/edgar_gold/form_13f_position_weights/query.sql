-- ============================================================
-- GOLD: 13F Position Weights
-- ============================================================
-- Description:
--   Per-position weight as a percentage of manager total AUM.
--   Amendment-aware via join to latest_filings CTE.
--   Requires edgar_gold.form_13f_manager_aum to be populated first.
--
-- Sources:
--   edgar_silver.form_13f_holdings
--   edgar_silver.form_13f_filings
--   edgar_gold.form_13f_manager_aum
--
-- Refresh mode: FULL — recomputed whenever AUM changes.
--
-- ============================================================
-- Mathematical Formula (LaTeX):
--
--   w_{cik,\, cusip,\, period}
--       = \frac{\text{value\_usd}_{cik,\, cusip,\, period}}
--              {\text{AUM}_{cik,\, period}}
--         \times 100
--
--   where:
--     value_usd = reported market value of the position
--     AUM       = total_aum_usd from edgar_gold.form_13f_manager_aum
--     result    = percentage weight in range [0, 100]
--
-- ============================================================

WITH latest_filings AS (
    -- Resolve to the latest amendment per (cik, report_period)
    SELECT
        cik,
        report_period,
        argMax(accession_no, filed_at) AS latest_accession_no
    FROM edgar_silver.form_13f_filings
    WHERE form_type IN ('13F-HR', '13F-HR/A')
    GROUP BY cik, report_period
)

SELECT
    h.cik,
    h.manager_name,
    h.report_period,
    h.cusip,
    h.issuer,
    h.ticker,

    CAST(h.value_usd AS Int64)          AS value_usd,
    h.shares,

    round(
        h.value_usd / nullIf(aum.total_aum_usd, 0) * 100,
        6
    )                                   AS position_weight_pct,

    now()                               AS _computed_at,
    '{{ ds }}'                          AS _execution_date

FROM edgar_silver.form_13f_holdings h

INNER JOIN latest_filings lf
    ON  h.cik           = lf.cik
    AND h.report_period = lf.report_period
    AND h.accession_no  = lf.latest_accession_no

INNER JOIN edgar_gold.form_13f_manager_aum aum
    ON  h.cik           = aum.cik
    AND h.report_period = aum.report_period

WHERE h.value_usd > 0
  AND aum.total_aum_usd > 0
  AND h.cusip IS NOT NULL
  AND h.cusip != ''
