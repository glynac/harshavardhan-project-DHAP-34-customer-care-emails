SELECT
    -- Filing identifier
    trimBoth(COALESCE(accession_no, '')) as accession_no,

    -- Filer identifiers
    -- leftPad cik to canonical 10-digit zero-padded form. See
    -- form_13f_holdings/query.sql for the full rationale; same pattern.
    leftPad(trimBoth(COALESCE(cik, '')), 10, '0') as cik,
    trimBoth(COALESCE(manager_name, '')) as manager_name,

    -- Form metadata
    trimBoth(COALESCE(form_type, '')) as form_type,
    COALESCE(is_amendment, false) as is_amendment,
    amendment_no,
    amends_accession,

    -- Filing dates
    filed_at,
    report_period,

    -- Filer address
    street1,
    street2,
    city,
    state,
    zipcode,

    -- Signer information
    signer_name,
    signer_title,
    signer_phone,

    -- Holdings summary
    total_holdings_count,
    total_value_usd,

    -- Source tracking
    raw_sgml_path,
    ingested_at,

    -- System columns
    now() as _loaded_at,
    'edgar.form_13f_filings_raw' as _source_table,
    ingested_at as _source_timestamp

FROM edgar.form_13f_filings_raw
WHERE accession_no IS NOT NULL
  AND accession_no != ''
  AND cik IS NOT NULL
  AND cik != ''
QUALIFY ROW_NUMBER() OVER (
    PARTITION BY
        accession_no
    ORDER BY ingested_at DESC
) = 1
