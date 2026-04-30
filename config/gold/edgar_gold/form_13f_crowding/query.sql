-- ============================================================
-- GOLD: 13F Crowding Metrics
-- ============================================================
-- Description:
--   Cross-filer crowding signal per security per quarter.
--   Computes holder count, total institutional ownership,
--   QoQ holder momentum, and HHI ownership concentration.
--   Amendment-aware — resolves to latest filing per manager
--   before cross-filer aggregation.
--
-- Sources:
--   edgar_silver.form_13f_holdings
--   edgar_silver.form_13f_filings
--
-- Refresh mode: FULL — window functions over full history required
--   for prev-period values.
--
-- Implementation note:
--   HHI computed in closed form within the same GROUP BY as
--   holder_count and total value, avoiding the prior period_totals
--   re-join. See identity below.
--
-- ============================================================
-- Mathematical Formulas (LaTeX):
--
--   Holder Count:
--     H_{c,\, p} = \left|\{cik : \text{value\_usd} > 0\}\right|
--
--   Total Institutional Ownership:
--     TIO_{c,\, p} = \sum_{i=1}^{H} \text{value\_usd}_{i}
--
--   Holder Count Delta:
--     \Delta H_{c} = H_{c,\, t} - H_{c,\, t-1}
--
--   Herfindahl-Hirschman Index (HHI):
--     HHI_{c,\, p}
--       = \sum_{i=1}^{H} \left(\frac{v_i}{TIO_{c,\, p}} \times 100\right)^{2}
--       = \frac{10000 \cdot \sum_{i} v_i^{2}}{\bigl(\sum_{i} v_i\bigr)^{2}}
--
--     Closed form on the right enables a single-pass aggregate.
--
--   HHI bands (USDOJ):
--     <  1500 : Unconcentrated
--     1500-2500 : Moderately concentrated
--     >  2500 : Highly concentrated (crowding risk elevated)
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
    -- Amendment-resolved holdings scoped to valid CUSIPs and positive values
    SELECT
        h.cik,
        h.cusip,
        h.report_period,
        h.value_usd
    FROM edgar_silver.form_13f_holdings h
    INNER JOIN latest_filings lf
        ON  h.cik           = lf.cik
        AND h.report_period = lf.report_period
        AND h.accession_no  = lf.latest_accession_no
    WHERE h.value_usd > 0
      AND h.cusip IS NOT NULL
      AND h.cusip != ''
),

period_metrics AS (
    -- Single-pass aggregation: holder count, TIO, and HHI together.
    -- HHI uses closed form HHI = 10000 * Σv² / (Σv)² so it nests
    -- cleanly inside one GROUP BY without a re-join to per-row v_i.
    SELECT
        cusip,
        report_period,
        toUInt32(uniqExact(cik))                    AS holder_count,
        CAST(SUM(value_usd) AS Int64)               AS total_institutional_value_usd,
        round(
            10000.0 * SUM(value_usd * value_usd)
                    / pow(SUM(value_usd), 2),
            2
        )                                           AS herfindahl_index
    FROM latest_holdings
    GROUP BY cusip, report_period
)

SELECT
    cusip,
    report_period,
    holder_count,
    total_institutional_value_usd,
    prev_holder_count,
    toInt32(holder_count) - toInt32(COALESCE(prev_holder_count, holder_count))
                                                                AS holder_count_delta,
    prev_total_value_usd,
    herfindahl_index,
    now()                                                       AS _computed_at,
    '{{ ds }}'                                                  AS _execution_date

FROM (
    -- Lag computed once per (cusip, report_period); reused for value and delta
    SELECT
        cusip,
        report_period,
        holder_count,
        total_institutional_value_usd,
        herfindahl_index,
        lagInFrame(toNullable(holder_count), 1, NULL)
            OVER w                              AS prev_holder_count,
        lagInFrame(toNullable(total_institutional_value_usd), 1, NULL)
            OVER w                              AS prev_total_value_usd
    FROM period_metrics
    WINDOW w AS (PARTITION BY cusip ORDER BY report_period)
)
