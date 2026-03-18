SELECT
    -- Holding identifier
    trimBoth(COALESCE(id, '')) as id,

    -- Account and asset references
    trimBoth(COALESCE(account_id, '')) as account_id,
    trimBoth(COALESCE(asset_id, '')) as asset_id,

    -- As-of date (Int32 in raw → Nullable(DateTime64) via toString)
    parseDateTime64BestEffortOrNull(toString(as_of_date)) as as_of_date,

    -- Position details
    COALESCE(units, 0) as units,
    toDecimal64OrZero(toString(market_value), 4) as market_value,

    -- Holding flags (Int32 0/1 in raw → Bool)
    COALESCE(discretionary, 0) != 0 as discretionary,
    COALESCE(supervised, 0) != 0 as supervised,
    COALESCE(billable, 0) != 0 as billable,
    COALESCE(money_market, false) as money_market,
    COALESCE(cash, false) as cash,
    COALESCE(long_holding, false) as long_holding,
    COALESCE(is_manual, false) as is_manual,

    -- Discretion and authority (Int32 codes in raw)
    COALESCE(investment_discretion, 0) as investment_discretion,
    COALESCE(voting_authority, 0) as voting_authority,

    -- Pricing factors (Int32 in raw)
    COALESCE(price_factor, 0) as price_factor,
    COALESCE(paydown_factor, 0) as paydown_factor,

    -- Fixed income attributes
    COALESCE(coupon_rate, 0) as coupon_rate,
    COALESCE(muni_state, 0) as muni_state,
    COALESCE(call_date, 0) as call_date,
    toDecimal64OrZero(toString(yield), 6) as yield,
    COALESCE(maturity_date, 0) as maturity_date,
    COALESCE(accrual, 0) as accrual,

    -- Organization and partition keys
    glynac_organization_id,
    processing_date,

    -- System columns
    now() as _loaded_at,
    'blackdiamond.holdings_raw' as _source_table,
    processing_date as _source_timestamp

FROM blackdiamond.holdings_raw
WHERE id IS NOT NULL AND id != ''
  AND account_id IS NOT NULL AND account_id != ''
  AND glynac_organization_id IS NOT NULL AND glynac_organization_id != ''
QUALIFY ROW_NUMBER() OVER (
    PARTITION BY glynac_organization_id, id, processing_date
    ORDER BY as_of_date DESC
) = 1
