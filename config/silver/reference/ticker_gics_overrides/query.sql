-- ============================================================
-- Silver: Per-Ticker GICS Sector Overrides
-- ============================================================
-- Pass-through with two minor normalizations:
--   * ticker uppercased (defends against analyst typos in CSV)
--   * notes NULL-normalized so missing notes don't fail NOT NULL checks
-- ============================================================

SELECT
    upper(ticker)                AS ticker,
    gics_sector_code,
    gics_sector_name,
    source,
    curated_by,
    toDate(curated_at)           AS curated_at,
    nullIf(notes, '')            AS notes,
    now()                        AS _loaded_at,
    'static_csv'                 AS _source_table,
    now()                        AS _source_timestamp
FROM csv_source
