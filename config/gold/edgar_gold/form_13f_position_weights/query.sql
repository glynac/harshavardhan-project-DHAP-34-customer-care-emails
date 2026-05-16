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
-- Grain:
--   One row per (cik, report_period, cusip).
--   Silver may carry multiple rows for the same cusip when a
--   manager holds both put and call options on the same security;
--   we SUM their gross values into a single position here, since
--   downstream tables operate at the cusip grain only.
--
-- ============================================================
-- Mathematical Formula (LaTeX):
--
--   w_{cik,\, cusip,\, period}
--       = \frac{\displaystyle\sum_{i \in \{put,\,call\}}
--                 \text{value\_usd}_{cik,\, cusip,\, period,\, i}}
--              {\text{AUM}_{cik,\, period}}
--         \times 100
--
--   AUM = total_aum_usd from edgar_gold.form_13f_manager_aum
--   result ∈ [0, 100] — percentage of manager AUM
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

SELECT *
FROM (
    SELECT
        h.cik                                               AS cik,
        any(h.manager_name)                                 AS manager_name,
        h.report_period                                     AS report_period,
        h.cusip                                             AS cusip,
        any(h.issuer)                                       AS issuer,
        any(h.ticker)                                       AS ticker,

        CAST(SUM(h.value_usd) AS Int64)                     AS value_usd,
        SUM(h.shares)                                       AS shares,

        round(
            SUM(h.value_usd) / nullIf(any(aum.total_aum_usd), 0) * 100,
            6
        )                                                   AS position_weight_pct,

        now()                                               AS _computed_at,
        '{{ ds }}'                                          AS _execution_date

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

    -- GROUP BY natural key only — collapses put/call rows for the same cusip
    GROUP BY h.cik, h.report_period, h.cusip
)
-- Terminal dedup: defense-in-depth against any duplicate that slipped past
-- the GROUP BY. Picks the row with the largest position weight — if a
-- duplicate ever appears it represents an over-counted weight, so keeping
-- the larger value is conservative for downstream concentration metrics.
QUALIFY ROW_NUMBER() OVER (
    PARTITION BY cik, report_period, cusip
    ORDER BY position_weight_pct DESC
) = 1
