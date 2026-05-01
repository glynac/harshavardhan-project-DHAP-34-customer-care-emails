-- ============================================================
-- GOLD: 13F Sector Exposure
-- ============================================================
-- Description:
--   Cross-filer asset class and market sector exposure per
--   quarter. Aggregated up from form_13f_concentration —
--   no raw holdings join needed at this layer.
--
--   Captures total institutional capital per dimension bucket
--   plus QoQ delta to surface rotation trends across managers.
--
-- Sources:
--   edgar_gold.form_13f_concentration  (must exist)
--
-- Refresh mode: FULL.
--
-- ============================================================
-- Mathematical Formulas (LaTeX):
--
--   Total Institutional Capital:
--     TIC_{period,\, dim,\, val}
--         = \sum_{i=1}^{M} \text{total\_value\_usd}_{i}
--
--     where M = managers with exposure to this bucket
--
--   Flow Delta:
--     \Delta_{dim,\, val} = TIC_{t} - TIC_{t-1}
--
--     positive  = capital rotating INTO the bucket
--     negative  = capital rotating OUT of the bucket
--
-- ============================================================

WITH period_buckets AS (
    -- Aggregate across all managers per (period, dimension, value)
    SELECT
        report_period,
        dimension,
        dimension_value,
        CAST(SUM(total_value_usd) AS Int64)     AS total_value_usd,
        toUInt32(uniqExact(cik))                AS holder_count
    FROM edgar_gold.form_13f_concentration
    GROUP BY report_period, dimension, dimension_value
),

with_lag AS (
    -- Single window pass: lag both metrics over the same partition/order
    SELECT
        report_period,
        dimension,
        dimension_value,
        total_value_usd,
        holder_count,
        lagInFrame(toNullable(total_value_usd), 1, NULL) OVER w     AS prev_total_value_usd,
        lagInFrame(toNullable(holder_count),    1, NULL) OVER w     AS prev_holder_count
    FROM period_buckets
    WINDOW w AS (
        PARTITION BY dimension, dimension_value
        ORDER BY report_period
    )
)

SELECT *
FROM (
    SELECT
        report_period,
        dimension,
        dimension_value,
        total_value_usd,
        holder_count,
        prev_total_value_usd,
        toInt64(total_value_usd) - toInt64(COALESCE(prev_total_value_usd, total_value_usd))
                                                    AS flow_delta,
        prev_holder_count,
        toInt32(holder_count) - toInt32(COALESCE(prev_holder_count, holder_count))
                                                    AS holder_count_delta,

        now()                                       AS _computed_at,
        '{{ ds }}'                                  AS _execution_date

    FROM with_lag
)
-- Terminal dedup: defense-in-depth against any duplicate that slipped past
-- the period_buckets GROUP BY.
QUALIFY ROW_NUMBER() OVER (
    PARTITION BY report_period, dimension, dimension_value
    ORDER BY _computed_at DESC
) = 1
