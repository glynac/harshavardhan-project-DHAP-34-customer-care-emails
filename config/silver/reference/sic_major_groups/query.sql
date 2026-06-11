-- ============================================================
-- Silver: SEC SIC Major Groups
-- ============================================================
-- Pass-through from data.csv with two normalizations:
--   1. sic_major_group is leftPad-ed to 2 digits with leading zeros.
--      ClickHouse's CSVWithNames format infers numeric type for fields
--      that look like integers, so unquoted '01' .. '09' in data.csv
--      get coerced to 1 .. 9 (Int8) and then to '1' .. '9' on String
--      conversion -- losing the leading zero. leftPad restores it so
--      sic_format checks AND any future join with sic_gics_crosswalk
--      land on the same canonical 2-digit form.
--   2. NULL-normalization on optional columns.
-- ============================================================

SELECT
    leftPad(toString(sic_major_group), 2, '0') AS sic_major_group,
    description,
    nullIf(division, '')         AS division,
    nullIf(division_name, '')    AS division_name,
    now()                        AS _loaded_at,
    'static_csv'                 AS _source_table,
    now()                        AS _source_timestamp
FROM csv_source
