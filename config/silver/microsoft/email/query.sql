SELECT
    -- Core email identifier
    trimBoth(COALESCE(email_id, ''))               AS email_id,
    glynac_organization_id,

    -- Mailbox owner
    trimBoth(COALESCE(user_upn, ''))               AS user_upn,

    -- Email content
    trimBoth(COALESCE(subject, ''))                AS subject,
    trimBoth(COALESCE(body_preview, ''))           AS body_preview,
    trimBoth(COALESCE(importance, ''))             AS importance,
    trimBoth(COALESCE(folder_name, ''))            AS folder_name,

    -- Date/time fields
    parseDateTime64BestEffortOrNull(toString(received_date_time)) AS received_date_time,
    parseDateTime64BestEffortOrNull(toString(sent_date_time))     AS sent_date_time,

    -- Flags (Nullable(Bool) in Bronze — coalesce to false)
    COALESCE(has_attachments, false) AS has_attachments,
    COALESCE(is_draft, false)        AS is_draft,
    COALESCE(is_read, false)         AS is_read,

    -- Sender / recipients
    trimBoth(COALESCE(from_address, ''))           AS from_address,
    trimBoth(COALESCE(to_recipients_json, ''))     AS to_recipients_json,
    trimBoth(COALESCE(cc_recipients_json, ''))     AS cc_recipients_json,

    -- Entity metadata
    trimBoth(COALESCE(entity_type, ''))            AS entity_type,

    -- Scan / batch ingestion metadata
    trimBoth(COALESCE(scan_id, ''))                AS scan_id,
    COALESCE(batch_offset, 0)                      AS batch_offset,
    COALESCE(batch_size, 0)                        AS batch_size,
    COALESCE(batch_number, 0)                      AS batch_number,
    parseDateTime64BestEffortOrNull(toString(scan_timestamp)) AS scan_timestamp,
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
    now()                              AS _loaded_at,
    'microsoft.email_raw'              AS _source_table,
    parseDateTime64BestEffortOrNull(toString(processing_timestamp)) AS _source_timestamp

FROM microsoft.email_raw
WHERE email_id IS NOT NULL AND email_id != ''
  AND glynac_organization_id IS NOT NULL AND glynac_organization_id != ''
QUALIFY ROW_NUMBER() OVER (
    PARTITION BY email_id, glynac_organization_id, processing_timestamp, processing_date
    ORDER BY parseDateTime64BestEffortOrNull(toString(processing_timestamp)) DESC
) = 1
