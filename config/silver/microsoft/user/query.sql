SELECT
    -- Core user identifier
    trimBoth(COALESCE(user_id, ''))                AS user_id,
    glynac_organization_id,

    -- Identity fields
    trimBoth(COALESCE(user_principal_name, ''))    AS user_principal_name,
    trimBoth(COALESCE(display_name, ''))           AS display_name,
    trimBoth(COALESCE(mail, ''))                   AS mail,

    -- Name components
    trimBoth(COALESCE(given_name, ''))             AS given_name,
    trimBoth(COALESCE(surname, ''))                AS surname,

    -- Contact information
    trimBoth(COALESCE(mobile_phone, ''))           AS mobile_phone,

    -- Entity metadata
    trimBoth(COALESCE(entity_type, ''))            AS entity_type,

    -- Scan / batch ingestion metadata
    trimBoth(COALESCE(scan_id, ''))                AS scan_id,
    COALESCE(batch_offset, 0)                      AS batch_offset,
    COALESCE(batch_size, 0)                        AS batch_size,
    COALESCE(batch_number, 0)                      AS batch_number,
    trimBoth(COALESCE(scan_timestamp, ''))          AS scan_timestamp,
    trimBoth(COALESCE(batch_status, ''))            AS batch_status,
    trimBoth(COALESCE(message_type, ''))            AS message_type,

    -- Pagination metadata
    COALESCE(pagination_total, 0)                  AS pagination_total,
    COALESCE(pagination_offset, 0)                 AS pagination_offset,
    COALESCE(pagination_limit, 0)                  AS pagination_limit,
    COALESCE(pagination_has_more, false)            AS pagination_has_more,

    -- Processing metadata
    processing_date,
    parseDateTime64BestEffortOrNull(toString(processing_timestamp)) AS processing_timestamp,

    -- System columns
    now()                             AS _loaded_at,
    'microsoft.user_raw'              AS _source_table,
    parseDateTime64BestEffortOrNull(toString(processing_timestamp)) AS _source_timestamp

FROM microsoft.user_raw
WHERE user_id IS NOT NULL AND user_id != ''
  AND glynac_organization_id IS NOT NULL AND glynac_organization_id != ''
QUALIFY ROW_NUMBER() OVER (
    PARTITION BY user_id, glynac_organization_id, processing_timestamp, processing_date
    ORDER BY parseDateTime64BestEffortOrNull(toString(processing_timestamp)) DESC
) = 1
