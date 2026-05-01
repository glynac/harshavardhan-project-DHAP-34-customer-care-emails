-- ============================================================
-- GOLD: 13F Crowding Metrics
-- ============================================================
-- Description:
--   Cross-filer crowding signal per security per quarter.
--   Computes holder count, total institutional ownership,
--   QoQ holder momentum, HHI ownership concentration, and
--   weight distribution across holders.
--   Amendment-aware — resolves to latest filing per manager
--   before cross-filer aggregation.
--
-- Sources:
--   edgar_silver.form_13f_holdings
--   edgar_silver.form_13f_filings
--   edgar_gold.form_13f_position_weights   ← new dependency
--
-- Refresh mode: FULL — window functions over full history required
--   for prev-period values.
--
-- Implementation note:
--   HHI computed in closed form within the same GROUP BY as
--   holder_count and total value, avoiding a re-join to per-row v_i.
--   avg_position_weight_pct and max_position_weight_pct added from
--   form_13f_position_weights to surface how significant this holding
--   is across managers' own portfolios — distinct from raw value concentration.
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
--   Average Portfolio Weight:
--     \bar{w}_{c,\, p}
--       = \frac{1}{H} \sum_{i=1}^{H} w_{i}
--
--     where w_{i} = position\_weight\_pct of holder i from
--     form\_13f\_position\_weights. Measures how significant
--     this security is in the average holder's own portfolio.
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
    -- Amendment-resolved holdings scoped to valid CUSIPs and positive values.
    -- Joined with form_13f_position_weights to bring in per-holder weight.
    -- LEFT JOIN — weight may be null if position_weights not yet computed
    -- for this period; COALESCE to 0 in the aggregate below.
    SELECT
        h.cik                                       AS cik,
        h.cusip                                     AS cusip,
        h.report_period                             AS report_period,
        h.value_usd                                 AS value_usd,
        COALESCE(pw.position_weight_pct, 0.0)       AS position_weight_pct
    FROM edgar_silver.form_13f_holdings h
    INNER JOIN latest_filings lf
        ON  h.cik           = lf.cik
        AND h.report_period = lf.report_period
        AND h.accession_no  = lf.latest_accession_no
    LEFT JOIN edgar_gold.form_13f_position_weights pw
        ON  pw.cik          = h.cik
        AND pw.report_period = h.report_period
        AND pw.cusip         = h.cusip
    WHERE h.value_usd > 0
      AND h.cusip IS NOT NULL
      AND h.cusip != ''
),

period_metrics AS (
    -- Single-pass aggregation: holder count, TIO, HHI, and weight stats together.
    -- HHI uses closed form: HHI = 10000 * Σv² / (Σv)²
    -- avg/max position_weight_pct surface portfolio significance across holders.
    SELECT
        cusip,
        report_period,
        toUInt32(uniqExact(cik))                    AS holder_count,
        CAST(SUM(value_usd) AS Int64)               AS total_institutional_value_usd,
        round(
            10000.0 * SUM(value_usd * value_usd)
                    / pow(SUM(value_usd), 2),
            2
        )                                           AS herfindahl_index,
        -- Average portfolio weight across all holders this quarter
        round(AVG(position_weight_pct), 6)          AS avg_position_weight_pct,
        -- Max portfolio weight — identifies who has the most concentrated bet
        round(MAX(position_weight_pct), 6)          AS max_position_weight_pct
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
    avg_position_weight_pct,
    max_position_weight_pct,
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
        avg_position_weight_pct,
        max_position_weight_pct,
        lagInFrame(toNullable(holder_count), 1, NULL)
            OVER w                              AS prev_holder_count,
        lagInFrame(toNullable(total_institutional_value_usd), 1, NULL)
            OVER w                              AS prev_total_value_usd
    FROM period_metrics
    WINDOW w AS (PARTITION BY cusip ORDER BY report_period)
)
-- Terminal dedup: defense-in-depth against any duplicate that slipped past
-- the period_metrics GROUP BY.
QUALIFY ROW_NUMBER() OVER (
    PARTITION BY cusip, report_period
    ORDER BY _computed_at DESC
) = 1