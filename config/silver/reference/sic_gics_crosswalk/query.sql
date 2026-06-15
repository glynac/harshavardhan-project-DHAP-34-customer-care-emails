-- ============================================================
-- Silver: SIC -> GICS Sector Crosswalk
-- ============================================================
-- Pass-through with three normalizations:
--   1. sic_major_group leftPad-ed to 2 digits with leading zeros, for
--      the same CSVWithNames numeric-coercion reason documented in
--      sic_major_groups/query.sql. Keeps both tables on the same
--      canonical key so JOINs in gold always match.
--   2. NULL-normalization on notes.
--   3. Defensive lowercase on confidence (so 'High' / 'HIGH' / 'high'
--      all unify -- the tests.yaml confidence_in_allowed_set check
--      expects exact lowercase values).
-- ============================================================

SELECT
    leftPad(toString(sic_major_group), 2, '0') AS sic_major_group,
    gics_sector_code,
    gics_sector_name,
    lowerUTF8(confidence)        AS confidence,
    nullIf(notes, '')            AS notes,
    now()                        AS _loaded_at,
    'static_csv'                 AS _source_table,
    now()                        AS _source_timestamp
FROM csv_source
