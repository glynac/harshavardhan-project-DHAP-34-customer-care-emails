SELECT
    -- Filing identifier
    trim(COALESCE(accession_no, '')) as accession_no,

    -- Filer identifiers
    trim(COALESCE(cik, '')) as cik,
    trim(COALESCE(manager_name, '')) as manager_name,

    -- Filing period and form metadata
    report_period,
    trim(COALESCE(form_type, '')) as form_type,
    COALESCE(is_amendment, false) as is_amendment,
    amendment_no,
    filed_at,
    amends_accession,

    -- Security identifiers
    cusip,
    trim(COALESCE(issuer, '')) as issuer,
    ticker,
    share_class,

    -- Position details
    value_usd,
    shares,
    holding_type,
    put_call,
    investment_discretion,

    -- Voting authority
    voting_sole,
    voting_shared,
    voting_none,

    -- FIGI / Bloomberg identifiers
    figi,
    composite_figi,
    share_class_figi,
    figi_name,
    figi_ticker,
    figi_exch_code,

    -- Security classification
    security_type,
    security_type2,
    market_sector,
    security_description,

    -- Source tracking
    ingested_at,

    -- System columns
    now() as _loaded_at,
    'edgar.form_13f_holdings_raw' as _source_table,
    ingested_at as _source_timestamp

FROM edgar.form_13f_holdings_raw
WHERE accession_no IS NOT NULL
  AND accession_no != ''
  AND cik IS NOT NULL
  AND cik != ''
QUALIFY ROW_NUMBER() OVER (
    PARTITION BY
        accession_no, cik, manager_name, report_period, form_type, is_amendment, amendment_no, filed_at, amends_accession,
        cusip, issuer, ticker, share_class, value_usd, shares, holding_type, put_call, investment_discretion,
        voting_sole, voting_shared, voting_none,
        figi, composite_figi, share_class_figi, figi_name, figi_ticker, figi_exch_code,
        security_type, security_type2, market_sector, security_description
    ORDER BY ingested_at DESC
) = 1
