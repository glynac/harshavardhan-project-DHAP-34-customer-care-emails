-- ============================================================
-- GOLD: 13F Clone Similarity
-- ============================================================
-- Description:
--   Pairwise weighted Jaccard similarity between institutional
--   managers within the same AUM tier per quarter. Tier scope
--   ensures meaningful comparisons — cross-tier pairs (e.g. a
--   $500M RIA vs BlackRock) are excluded.
--
-- AUM Tier Boundaries (hardcoded):
--   mega  : total_aum_usd >  100,000,000,000
--   large : total_aum_usd >   10,000,000,000
--   mid   : total_aum_usd >    1,000,000,000
--   small : total_aum_usd >=     100,000,000
--
-- Sources:
--   edgar_gold.form_13f_position_weights  (must exist)
--   edgar_gold.form_13f_manager_aum       (must exist)
--
-- Refresh mode: FULL — pairwise computation cannot be incrementalised.
--
-- ============================================================
-- Mathematical Formula (LaTeX):
--
--   J(A, B)
--       = \frac{\displaystyle\sum_{i \in A \cap B}
--                 \min\!\bigl(w^{A}_{i},\, w^{B}_{i}\bigr)}
--              {\displaystyle\sum_{i \in A \cup B}
--                 \max\!\bigl(w^{A}_{i},\, w^{B}_{i}\bigr)}
--
--   Closed-form denominator (avoids materialising A ∪ B):
--
--     \sum_{i \in A \cup B} \max(w^{A}_{i}, w^{B}_{i})
--         = W_{A} + W_{B} - \sum_{i \in A \cap B} \min(w^{A}_{i}, w^{B}_{i})
--
--   Proof: for each i ∈ A ∩ B, w_a + w_b = max + min,
--          so subtracting Σ min from W_a + W_b cancels the
--          double-counted shared CUSIPs and leaves Σ max over A ∪ B
--          plus Σ w over the symmetric difference.
--
--   ⇒ J = num / (W_a + W_b − num)
--
--   This eliminates the expensive UNION ALL across exclusive
--   CUSIPs — only the intersection self-join is required.
--
--   Range: J ∈ [0, 1].  0 = no overlap, 1 = identical portfolios.
--
-- ============================================================

WITH tiered_managers AS (
    -- Assign AUM tier; drop sub-$100M filers (below 13F threshold)
    SELECT
        cik,
        manager_name,
        report_period,
        multiIf(
            total_aum_usd >  100000000000, 'mega',
            total_aum_usd >   10000000000, 'large',
            total_aum_usd >    1000000000, 'mid',
            'small'
        ) AS aum_tier
    FROM edgar_gold.form_13f_manager_aum
    WHERE total_aum_usd >= 100000000
),

weights AS (
    -- Tier-scoped position weights with tier annotated for cheap join filter.
    -- Columns aliased explicitly so qualifier doesn't leak through to outer
    -- CTEs (the new analyzer is strict about implicit name propagation).
    SELECT
        pw.cik                  AS cik,
        em.manager_name         AS manager_name,
        pw.report_period        AS report_period,
        em.aum_tier             AS aum_tier,
        pw.cusip                AS cusip,
        pw.position_weight_pct  AS position_weight_pct
    FROM edgar_gold.form_13f_position_weights pw
    INNER JOIN tiered_managers em
        ON  pw.cik           = em.cik
        AND pw.report_period = em.report_period
    WHERE pw.cusip != ''
      AND pw.position_weight_pct > 0
),

manager_totals AS (
    -- Per-manager total weight (denominator base) and CUSIP count (output metadata)
    SELECT
        cik,
        report_period,
        SUM(position_weight_pct) AS total_weight,
        toUInt32(COUNT())        AS total_cusips
    FROM weights
    GROUP BY cik, report_period
),

pair_intersections AS (
    -- Within-tier pairwise intersection over shared CUSIPs only.
    -- cik_a < cik_b prevents symmetric duplicates and self-pairs.
    -- GROUP BY natural key only; manager_name and aum_tier are
    -- functionally determined by cik per period and resolved via any().
    SELECT
        a.cik                       AS cik_a,
        any(a.manager_name)         AS manager_name_a,
        b.cik                       AS cik_b,
        any(b.manager_name)         AS manager_name_b,
        a.report_period,
        any(a.aum_tier)             AS aum_tier,
        SUM(least(a.position_weight_pct, b.position_weight_pct)) AS sum_min_weights,
        toUInt32(COUNT())                                        AS overlapping_cusips
    FROM weights a
    INNER JOIN weights b
        ON  a.cusip          = b.cusip
        AND a.report_period  = b.report_period
        AND a.aum_tier       = b.aum_tier
        AND a.cik            < b.cik
    GROUP BY a.cik, b.cik, a.report_period
)

SELECT *
FROM (
    SELECT
        p.cik_a                 AS cik_a,
        p.manager_name_a        AS manager_name_a,
        p.cik_b                 AS cik_b,
        p.manager_name_b        AS manager_name_b,
        p.report_period         AS report_period,
        p.aum_tier              AS aum_tier,

        round(
            p.sum_min_weights / nullIf(
                mt_a.total_weight + mt_b.total_weight - p.sum_min_weights,
                0
            ),
            6
        )                   AS similarity_score,

        p.overlapping_cusips    AS overlapping_cusips,
        mt_a.total_cusips       AS total_cusips_a,
        mt_b.total_cusips       AS total_cusips_b,

        now()               AS _computed_at,
        '{{ ds }}'          AS _execution_date

    FROM pair_intersections p
    INNER JOIN manager_totals mt_a
        ON  p.cik_a         = mt_a.cik
        AND p.report_period = mt_a.report_period
    INNER JOIN manager_totals mt_b
        ON  p.cik_b         = mt_b.cik
        AND p.report_period = mt_b.report_period
)
-- Terminal dedup: defense-in-depth against any duplicate that slipped past
-- the pair_intersections GROUP BY.
QUALIFY ROW_NUMBER() OVER (
    PARTITION BY cik_a, cik_b, report_period
    ORDER BY _computed_at DESC
) = 1
SETTINGS
    -- The pairwise self-join on `weights` (a.cusip = b.cusip within tier)
    -- can build a very large right-side hash table — multi-quarter history
    -- × thousands of CUSIPs × hundreds of managers per tier. Default in-memory
    -- hash join blew the 4.5 GiB server memory cap during FillingRightJoinSide.
    --
    -- grace_hash spills the right-side hash table to disk in buckets when
    -- the threshold is hit. max_bytes_in_join MUST be < the server total cap
    -- (4.5 GiB) — otherwise the server kills the query before grace_hash gets
    -- a chance to spill. 1 GiB triggers spill well before pressure.
    join_algorithm = 'grace_hash',
    max_bytes_in_join = 1073741824,                 -- 1 GiB → spill before 4.5 GiB server cap
    grace_hash_join_initial_buckets = 32,           -- more buckets = smaller per-bucket footprint

    -- Spill sort + GROUP BY intermediates too (the sum_min_weights aggregation
    -- and the outer QUALIFY's window sort both benefit).
    max_bytes_before_external_group_by = 1073741824,    -- 1 GiB
    max_bytes_before_external_sort = 1073741824,        -- 1 GiB

    -- Reduce parallelism + block sizes so each in-flight piece of the
    -- pipeline (joins, INSERT merge) holds less data at once. Trade-off:
    -- slower wall-clock — the dag.yaml execution_timeout has headroom.
    max_threads = 2,
    max_block_size = 8192,
    max_insert_threads = 1,
    min_insert_block_size_rows = 0,
    min_insert_block_size_bytes = 0
