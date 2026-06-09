SELECT
    -- Identifiers
    -- BlackDiamond's tax_lots bronze stores id-typed columns as Int32 (asset_id,
    -- holding_id, tax_lot_id, account_id, cusip, display_cusip). toString() is a
    -- no-op on String inputs and safely renders Int as decimal — wrapping every
    -- id column makes this query resilient to BlackDiamond's varying typing
    -- without changing semantics for already-String columns.
    trimBoth(COALESCE(toString(tax_lot_id), '')) as tax_lot_id,
    trimBoth(COALESCE(toString(holding_id), '')) as holding_id,
    trimBoth(COALESCE(toString(account_id), '')) as account_id,
    toString(asset_id) as asset_id,

    -- Asset identification — ticker/asset_name/alternative_identifier are text
    -- fields in bronze; cusip + display_cusip are Int32 (see earlier fix).
    trimBoth(COALESCE(ticker, '')) as ticker,
    trimBoth(COALESCE(toString(cusip), '')) as cusip,
    trimBoth(COALESCE(toString(display_cusip), '')) as display_cusip,
    trimBoth(COALESCE(asset_name, '')) as asset_name,
    trimBoth(COALESCE(alternative_identifier, '')) as alternative_identifier,
    
    -- Dates
    toDate(parseDateTime64BestEffortOrNull(toString(trade_date))) as trade_date,
    toDate(parseDateTime64BestEffortOrNull(toString(open_date))) as open_date,
    
    -- Tax and status
    tax_status,
    
    -- Financial values
    COALESCE(emv, 0.0) as emv,
    toFloat64(COALESCE(units, 0)) as units,
    COALESCE(cost_basis, 0.0) as cost_basis,
    COALESCE(proceeds, 0.0) as proceeds,
    COALESCE(realized_lt, 0.0) as realized_lt,
    COALESCE(realized_st, 0.0) as realized_st,
    COALESCE(unrealized_lt, 0.0) as unrealized_lt,
    COALESCE(unrealized_st, 0.0) as unrealized_st,
    COALESCE(unit_cost, 0.0) as unit_cost,
    
    -- Additional fields
    accrual,
    COALESCE(price_factor, 1.0) as price_factor,
    COALESCE(paydown_factor, 1.0) as paydown_factor,
    ordinal,
    COALESCE(cash, false) as cash,
    
    -- Organization and partition keys
    glynac_organization_id,
    processing_date,
    
    -- System columns
    now() as _loaded_at,
    'blackdiamond.tax_lots_raw' as _source_table,
    processing_date as _source_timestamp

FROM blackdiamond.tax_lots_raw
WHERE tax_lot_id IS NOT NULL
  AND tax_lot_id != ''
  AND account_id IS NOT NULL
  AND account_id != ''
  AND glynac_organization_id IS NOT NULL
  AND glynac_organization_id != ''
QUALIFY ROW_NUMBER() OVER (
    PARTITION BY glynac_organization_id, tax_lot_id, processing_date 
    ORDER BY toDate(parseDateTime64BestEffortOrNull(toString(open_date))) DESC NULLS LAST,
             ordinal DESC NULLS LAST
) = 1