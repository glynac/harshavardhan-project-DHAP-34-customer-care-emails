SELECT
    -- Contact identifier
    trimBoth(COALESCE(id, ''))         AS id,

    -- Name components
    trimBoth(COALESCE(first_name, '')) AS first_name,
    trimBoth(COALESCE(last_name, ''))  AS last_name,

    -- Role and primary flag
    COALESCE(is_primary, false)        AS is_primary,
    trimBoth(COALESCE(role, ''))       AS role,

    -- Organization and partition keys
    glynac_organization_id,
    processing_date,

    -- System columns
    now()                              AS _loaded_at,
    'blackdiamond.contacts_raw'        AS _source_table,
    processing_date                    AS _source_timestamp

FROM blackdiamond.contacts_raw
WHERE id IS NOT NULL AND trimBoth(id) != ''
  AND glynac_organization_id IS NOT NULL AND glynac_organization_id != ''
QUALIFY ROW_NUMBER() OVER (
    PARTITION BY glynac_organization_id, id, processing_date
    ORDER BY is_primary DESC NULLS LAST
) = 1
