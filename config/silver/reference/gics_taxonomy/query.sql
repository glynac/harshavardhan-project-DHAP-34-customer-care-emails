-- ============================================================
-- Silver: GICS Sector Taxonomy
-- ============================================================
-- Pure pass-through from data.csv. The generator injects:
--
--     WITH csv_source AS (
--         SELECT * FROM s3('<endpoint>/airflow-configs/silver/reference/
--                           gics_taxonomy/data.csv',
--                          '<key>', '<secret>', 'CSVWithNames')
--     )
--
-- and we SELECT from that CTE. System columns are appended here so
-- they're consistent across all static_csv silver tables.
-- ============================================================

SELECT
    sector_code,
    sector_name,
    toDate(effective_date)                     AS effective_date,
    nullIf(notes, '')                          AS notes,
    now()                                      AS _loaded_at,
    'static_csv'                               AS _source_table,
    now()                                      AS _source_timestamp
FROM csv_source
