-- ============================================================
-- GOLD: 13F GICS Sector Exposure
-- ============================================================
-- Description:
--   Per-manager GICS sector exposure breakdown for each report period.
--   Combines amendment-resolved holdings with the 3-tier GICS resolution:
--     1. ticker_gics_overrides   (analyst-curated, per-ticker)
--     2. sic_gics_crosswalk      (SIC major group -> GICS sector default)
--     3. 'UNCLASSIFIED'          (no usable SIC)
--
-- Sources:
--   edgar_silver.form_13f_holdings        (positions)
--   edgar_silver.form_13f_filings         (amendment resolution)
--   edgar_silver.company_master           (CIK -> ticker -> SIC, partitioned by processing_date)
--   edgar_silver.sic_gics_crosswalk       (SIC -> GICS default)
--   edgar_silver.ticker_gics_overrides    (per-ticker overrides)
--
-- Refresh mode: FULL -- recomputed entirely each run.
--   Rationale: amendments can arrive for any prior quarter AND
--   the override / crosswalk tables can be edited for ANY historical
--   reclassification. Full rebuild ensures the latest curation
--   propagates to all historical quarters.
--
-- ============================================================
-- Mathematical Formula (LaTeX):
--
--   \text{ExposureValueUSD}_{cik,\, period,\, sector}
--       = \sum_{h \in H(cik, period, sector)} \text{value\_usd}_{h}
--
--   \text{ExposurePct}_{cik,\, period,\, sector}
--       = 100 \cdot \frac{\text{ExposureValueUSD}_{cik,\, period,\, sector}}
--                         {\sum_{s} \text{ExposureValueUSD}_{cik,\, period,\, s}}
--
-- where H(cik, period, sector) = set of holdings for (cik, report_period)
-- resolved to the latest amendment AND assigned to `sector` via the
-- 3-tier classification.
--
-- ============================================================
-- Structural notes:
--
-- (1) exposure_pct is computed via JOIN to a pre-computed manager_totals
--     CTE rather than a `SUM(x) OVER (...)` window in the SELECT list.
--     ClickHouse 26.x's new query analyzer fails to resolve CTE columns
--     inside window-function PARTITION BY scope ("Unknown expression
--     identifier `cik` in scope ...") in certain CTE-chain shapes. The
--     pattern here mirrors form_13f_position_weights -- which avoids
--     the issue by JOIN-based normalization.
--
-- (2) gics_source is NOT in the GROUP BY (despite an earlier draft of
--     the plan suggesting it). The schema's primary key is
--     (cik, report_period, gics_sector_code) -- if multiple holdings
--     for one (cik, period, sector) come from DIFFERENT tiers
--     (override + crosswalk), they must collapse into a single row,
--     not three. argMax(gics_source, value_usd) picks the DOMINANT
--     tier so the gics_source column always reflects what was driving
--     the bulk of the exposure.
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

latest_company_master AS (
    SELECT
        cik,
        ticker,
        sic,
        sic_major_group
    FROM edgar_silver.company_master
    WHERE processing_date = (
        SELECT max(processing_date) FROM edgar_silver.company_master
    )
),

enriched_holdings AS (
    -- NOTE on explicit aliases: ClickHouse 26.x's new analyzer preserves
    -- table-qualified prefixes on CTE outputs when you don't alias --
    -- so `h.cik` (no alias) would be exposed as `h.cik`, not `cik`.
    -- Downstream CTEs referencing `cik` then fail with the confusing
    -- "Unknown expression identifier `cik`. Maybe you meant: ['cik']"
    -- (the suggestion is the same string because it's the bare column
    -- name, which conflicts with the qualified version). Aliasing every
    -- column AS its bare name keeps the CTE output normalized.
    SELECT
        h.cik                                                            AS cik,
        h.report_period                                                  AS report_period,
        h.value_usd                                                      AS value_usd,

        COALESCE(o.gics_sector_code, x.gics_sector_code, 'UNCLASSIFIED') AS gics_sector_code,
        COALESCE(o.gics_sector_name, x.gics_sector_name, 'Unclassified') AS gics_sector_name,
        CASE
            WHEN o.gics_sector_code IS NOT NULL THEN 'override'
            WHEN x.gics_sector_code IS NOT NULL THEN 'crosswalk'
            ELSE                                       'unclassified'
        END                                                              AS gics_source

    FROM edgar_silver.form_13f_holdings h

    INNER JOIN latest_filings lf
        ON  h.cik           = lf.cik
        AND h.report_period = lf.report_period
        AND h.accession_no  = lf.latest_accession_no

    LEFT JOIN edgar_silver.ticker_gics_overrides o
        ON o.ticker = h.ticker

    LEFT JOIN latest_company_master m
        ON m.ticker = h.ticker
    LEFT JOIN edgar_silver.sic_gics_crosswalk x
        ON x.sic_major_group = m.sic_major_group

    WHERE h.value_usd > 0
      AND h.cusip IS NOT NULL
      AND h.cusip != ''
),

sector_totals AS (
    -- One row per (cik, period, sector_code) -- matches the gold PK.
    -- gics_source is aggregated, NOT in the GROUP BY: argMax picks
    -- the tier responsible for the most value in this sector.
    SELECT
        cik,
        report_period,
        gics_sector_code,
        gics_sector_name,
        argMax(gics_source, value_usd)       AS gics_source,
        SUM(value_usd)                       AS sector_value,
        COUNT()                              AS sector_count
    FROM enriched_holdings
    GROUP BY
        cik,
        report_period,
        gics_sector_code,
        gics_sector_name
),

manager_totals AS (
    -- Per-(cik, period) denominator. Computed as a CTE so the outer
    -- SELECT can JOIN it in -- avoids `SUM(...) OVER (...)` which
    -- breaks the analyzer in this CTE chain shape.
    SELECT
        cik,
        report_period,
        SUM(sector_value) AS total_value
    FROM sector_totals
    GROUP BY cik, report_period
)

-- Single-level SELECT (no outer subquery wrapper, no QUALIFY).
--
-- Why no QUALIFY here, despite form_13f_position_weights using one:
-- (1) sector_totals's GROUP BY produces exactly one row per
--     (cik, report_period, gics_sector_code) by construction --
--     argMax aggregates gics_source so it cannot fan out.
-- (2) The ReplacingMergeTree merge step independently deduplicates on
--     ORDER BY = (report_period, cik, gics_sector_code), so even if
--     two runs were ever interleaved the latest _computed_at wins.
-- (3) Adding QUALIFY on top of the CTE-JOIN-CTE pattern triggers a
--     ClickHouse 26.x analyzer bug ("Unknown expression identifier
--     `cik` in scope sector_totals AS s. Maybe you meant: ['cik']")
--     where the QUALIFY's PARTITION BY can't resolve column references
--     across the join boundary. We sidestep it by removing the
--     redundant safety net.
SELECT
    s.cik                                                    AS cik,
    s.report_period                                          AS report_period,
    s.gics_sector_code                                       AS gics_sector_code,
    s.gics_sector_name                                       AS gics_sector_name,
    s.gics_source                                            AS gics_source,

    CAST(s.sector_value AS Int64)                            AS exposure_value_usd,
    CAST(s.sector_count AS Int32)                            AS position_count,

    CAST(
        round(
            100.0 * s.sector_value / nullIf(m.total_value, 0),
            6
        )
        AS Decimal(10, 6)
    )                                                        AS exposure_pct,

    now()                                                    AS _computed_at,
    '{{ ds }}'                                               AS _execution_date

FROM sector_totals s
INNER JOIN manager_totals m
    ON  s.cik           = m.cik
    AND s.report_period = m.report_period
