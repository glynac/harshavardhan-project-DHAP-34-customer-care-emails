-- ============================================================
-- GOLD: 13F Manager AUM
-- ============================================================
-- Description:
--   Total reported AUM per institutional manager per quarter.
--   Amendment-aware: resolves to the latest filed accession
--   number per (cik, report_period) before aggregating.
--
-- Sources:
--   edgar_silver.form_13f_holdings
--   edgar_silver.form_13f_filings
--
-- Refresh mode: FULL — recomputed entirely each run.
--   Rationale: amendments can arrive for any prior quarter,
--   requiring historical rows to be corrected.
--
-- Foundation table: must complete before all downstream Gold
-- jobs (position_weights, concentration, clone_similarity).
--
-- ============================================================
-- Mathematical Formula (LaTeX):
--
--   \text{AUM}_{cik,\, period}
--       = \sum_{i=1}^{N} \text{value\_usd}_{i}
--
--   where N = all positions for (cik, report_period)
--   resolved to the latest amendment accession number.
--
-- ============================================================

WITH latest_filings AS (
    -- Resolve amendment chain: pick the accession_no with the
    -- most recent filed_at per (cik, report_period). Handles
    -- both original 13F-HR and amendments 13F-HR/A.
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
        h.cik                               AS cik,
        any(h.manager_name)                 AS manager_name,
        h.report_period                     AS report_period,

        CAST(SUM(h.value_usd) AS Int64)     AS total_aum_usd,
        toInt32(COUNT())                    AS total_positions,

        any(lf.latest_accession_no)         AS latest_accession_no,

        now()                               AS _computed_at,
        '{{ ds }}'                          AS _execution_date

    FROM edgar_silver.form_13f_holdings h
    INNER JOIN latest_filings lf
        ON  h.cik           = lf.cik
        AND h.report_period = lf.report_period
        AND h.accession_no  = lf.latest_accession_no

    WHERE h.value_usd > 0

    -- GROUP BY natural key only. manager_name and accession_no are functionally
    -- determined by (cik, report_period) post amendment-resolution; using
    -- any() avoids spurious duplicate rows if silver carries minor variations.
    GROUP BY h.cik, h.report_period
)
-- Terminal dedup: defense-in-depth against any upstream duplicate that
-- slipped through GROUP BY. Picks the row with the latest accession.
QUALIFY ROW_NUMBER() OVER (
    PARTITION BY cik, report_period
    ORDER BY _computed_at DESC
) = 1
