SELECT
    -- Transaction identifier (Nullable(String) -> String, trimmed)
    trimBoth(COALESCE(transaction_id, '')) AS transaction_id,

    -- Account and holding references (all Nullable(String))
    trimBoth(COALESCE(holding_id, ''))       AS holding_id,
    trimBoth(COALESCE(account_id, ''))       AS account_id,
    trimBoth(COALESCE(account_number, ''))   AS account_number,

    -- Asset identification
    trimBoth(COALESCE(asset_id, ''))         AS asset_id,
    trimBoth(COALESCE(ticker, ''))           AS ticker,
    trimBoth(COALESCE(cusip, ''))            AS cusip,
    -- display_cusip is Nullable(Int32) — keep as Int32, default NULL to 0
    COALESCE(display_cusip, 0)               AS display_cusip,
    -- alternate_id is Nullable(Int32) — keep as Int32, default NULL to 0
    COALESCE(alternate_id, 0)               AS alternate_id,

    -- Financial values (Nullable(Float64) -> Decimal for precision)
    toDecimal64OrZero(toString(COALESCE(market_value, 0.0)), 4)  AS market_value,
    toDecimal64OrZero(toString(COALESCE(units, 0.0)), 8)         AS units,
    toDecimal64OrZero(toString(COALESCE(price, 0.0)), 6)         AS price,
    -- transaction_fee / account_fee are Nullable(Int64) — keep type, NULL -> 0
    COALESCE(transaction_fee, 0)             AS transaction_fee,
    COALESCE(account_fee, 0)                 AS account_fee,

    -- Transaction codes (sub_code is Nullable(Int32) — keep as Int32)
    trimBoth(COALESCE(toString(sub_code), ''))                    AS sub_code,
    trimBoth(COALESCE(toString(trans_code), ''))       AS trans_code,
    trimBoth(COALESCE(toString(transaction_type), '')) AS transaction_type,
    trimBoth(COALESCE(toString(transaction_sub_type), '')) AS transaction_sub_type,

    -- Descriptive fields (description, file_code_description, notes are Nullable(Int32))
    -- They hold numeric codes, not free text — keep as Int32, NULL -> 0
    COALESCE(toString(description), '')                 AS description,
    COALESCE(toString(file_code_description), '')       AS file_code_description,
    COALESCE(toString(notes), '')                        AS notes,

    -- Dates (Nullable(String) in YYYYMMDD format -> Nullable(Date))
    toDateOrNull(toString(return_date))      AS return_date,
    toDateOrNull(toString(settle_date))      AS settle_date,
    toDateOrNull(toString(trade_date))       AS trade_date,

    -- External references
    trimBoth(COALESCE(external_contra_account_id, '')) AS external_contra_account_id,
    -- action is Nullable(Int32) — keep as Int32
    COALESCE(action, 0)                      AS action,
    -- external_flow_affect is Nullable(String)
    trimBoth(COALESCE(external_flow_affect, '')) AS external_flow_affect,
    -- issue_type is Nullable(Int32) — keep as Int32
    COALESCE(issue_type, 0)                  AS issue_type,

    -- Organization and partition keys
    glynac_organization_id,
    processing_date,

    -- System columns
    now()                                    AS _loaded_at,
    'blackdiamond.transactions_raw'          AS _source_table,
    processing_date                          AS _source_timestamp

FROM blackdiamond.transactions_raw
WHERE transaction_id IS NOT NULL AND trimBoth(transaction_id) != ''
  AND account_id    IS NOT NULL AND trimBoth(account_id)    != ''
  AND glynac_organization_id IS NOT NULL AND glynac_organization_id != ''
QUALIFY ROW_NUMBER() OVER (
    PARTITION BY glynac_organization_id, transaction_id, processing_date
    ORDER BY toDateOrNull(toString(trade_date))  DESC NULLS LAST,
             toDateOrNull(toString(settle_date)) DESC NULLS LAST
) = 1