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
--   edgar_gold.form_13f_manager_aum
--
-- Refresh mode: FULL — amendments may revise any prior quarter.
--
-- Implementation note:
--   Uses ARRAY JOIN to fan each holding row into one row per
--   dimension. This is a single pass through silver holdings,
--   avoiding the duplicated scan + UNION ALL of the prior version.
--
-- ============================================================
-- Mathematical Formula (LaTeX):
--
--   \text{concentration\_pct}_{cik,\, period,\, dim,\, val}
--       = \frac{\displaystyle\sum_{i \in \text{bucket}} \text{value\_usd}_{i}}
--              {\text{AUM}_{cik,\, period}}
--         \times 100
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
    -- Single pass through holdings: emit one row per (holding, dimension).
    -- Nulls/blanks bucketed into 'Unknown' so they aren't silently dropped.
    -- Columns aliased explicitly so qualifiers don't leak through to the
    -- outer SELECT (the new analyzer is strict about implicit name propagation).
    SELECT
        h.cik              AS cik,
        h.manager_name     AS manager_name,
        h.report_period    AS report_period,
        h.value_usd        AS value_usd,
        dim.1              AS dimension,
        dim.2              AS dimension_value
    FROM edgar_silver.form_13f_holdings h
    INNER JOIN latest_filings lf
        ON  h.cik           = lf.cik
        AND h.report_period = lf.report_period
        AND h.accession_no  = lf.latest_accession_no
    ARRAY JOIN [
        ('market_sector', COALESCE(nullIf(trim(h.market_sector), ''), 'Unknown')),
        ('security_type', COALESCE(nullIf(trim(h.security_type), ''), 'Unknown'))
    ] AS dim
    WHERE h.value_usd > 0
)

SELECT
    h.cik,
    h.manager_name,
    h.report_period,
    h.dimension,
    h.dimension_value,

    CAST(SUM(h.value_usd) AS Int64)             AS total_value_usd,
    toUInt32(COUNT())                           AS position_count,

    round(
        SUM(h.value_usd) / nullIf(aum.total_aum_usd, 0) * 100,
        6
    )                                           AS concentration_pct,

    now()                                       AS _computed_at,
    '{{ ds }}'                                  AS _execution_date

FROM holdings_long h
INNER JOIN edgar_gold.form_13f_manager_aum aum
    ON  h.cik           = aum.cik
    AND h.report_period = aum.report_period

GROUP BY
    h.cik,
    h.manager_name,
    h.report_period,
    h.dimension,
    h.dimension_value,
    aum.total_aum_usd
