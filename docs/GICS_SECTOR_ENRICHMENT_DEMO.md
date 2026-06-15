# 13F Holdings → GICS Sector Enrichment

**Product team review request — GSCRUM-671**
*Last updated: 2026-06-12 · Status: implemented on dev, awaiting analyst sign-off*

---

## 1 · What we built (one-paragraph version)

Every quarterly 13F holding filed by an institutional manager now carries
a **GICS sector tag** — so questions like *"how much of Berkshire's
portfolio is in Financials vs IT?"* or *"which managers are over-weighting
Communication Services this quarter?"* can be answered with a single SQL
query. The tagging happens automatically every time the 13F data refreshes.

Available now in dev as `edgar_gold.form_13f_gics_exposure`.

---

## 2 · Why this matters

The product roadmap needed sector-level breakdowns of 13F holdings for:

- **Manager comparisons** — "Who is most concentrated in Health Care?"
- **Sector exposure analytics** — "Which sectors are the smart-money buying / selling QoQ?"
- **Peer-baseline analysis** (UC-2) — Required for the upcoming `thirteenf_allocation` tool
- **Risk dashboards** — Sector concentration alerts

SEC publishes 13F filings but **does not publish GICS** — only the older
SIC code from 1987. We bridge that gap.

---

## 3 · What you'll see — sample output

For one manager (Berkshire Hathaway), one quarter, the table looks like:

| cik | report_period | gics_sector_name | gics_source | exposure_value_usd | position_count | exposure_pct |
|---|---|---|---|---|---|---|
| 0001067983 | 2026-03-31 | Financials | crosswalk | $187,420,000,000 | 12 | 41.2 |
| 0001067983 | 2026-03-31 | Consumer Staples | crosswalk | $96,150,000,000 | 8 | 21.1 |
| 0001067983 | 2026-03-31 | Information Technology | **override** | $74,330,000,000 | 1 | 16.4 |
| 0001067983 | 2026-03-31 | Energy | crosswalk | $58,210,000,000 | 4 | 12.8 |
| 0001067983 | 2026-03-31 | Communication Services | override | $19,100,000,000 | 3 | 4.2 |
| 0001067983 | 2026-03-31 | Health Care | crosswalk | $11,640,000,000 | 5 | 2.6 |
| 0001067983 | 2026-03-31 | Consumer Discretionary | crosswalk | $7,840,000,000 | 6 | 1.7 |
| **Total** | | | | | **39** | **100.00** |

*(Numbers above are illustrative — run the SQL in §7 to get actual values from dev.)*

Each row also carries a `gics_source` column telling you which path
classified it:
- `override` — analyst-curated, per-ticker (e.g. AAPL → IT)
- `crosswalk` — SEC SIC code → GICS sector default mapping
- `unclassified` — no usable SIC; bucketed as "Unclassified"

---

## 4 · IMPORTANT — this is "estimated GICS", not licensed GICS

We are **NOT** using licensed S&P/MSCI GICS data. The CTO deferred that
($30K-500K/yr license) and approved an in-house approximation.

The methodology is:

```
Step 1: 13F holding has a ticker (e.g. "AAPL")
Step 2: We look up ticker in a per-ticker override table
        — IF MATCH, use that sector. DONE.
Step 3: ELSE look up the ticker's CIK in SEC's company master,
        get its SIC code (e.g. "3571")
        Look up SIC → GICS sector in our crosswalk (35 → Industrials...
        OR override exists because 3571 is computer hardware → IT).
Step 4: If neither matched, label it "Unclassified".
```

**Implications:**
- Product UI must label this as **"GICS Sector (estimated)"**, not plain
  "GICS Sector". Legal/trademark concern from product planning.
- The mapping is **as good as our crosswalk + override curation**. Errors
  in either propagate to every dashboard.
- When/if we license real GICS later, the column names stay the same so
  the upgrade is a one-line config swap — no dashboard rebuild.

---

## 5 · What we need from you (THIS IS THE ASK)

Three datasets that need product-team / analyst review **before this can
go to prod**. All three are CSVs in version control — easy to edit, PR-
reviewable, auditable.

### 5a. `ticker_gics_overrides` — 55 hand-picked tickers

Tickers where the SEC's SIC code points to the wrong GICS sector. We
seeded this with high-AUM cases from S&P's 2025 GICS structure:

- **22 Communication Services tickers** (META, GOOGL, GOOG, SNAP, PINS,
  MTCH, NFLX, ROKU, DIS, T, VZ, TMUS, CMCSA, CHTR, EA, TTWO, RBLX, WBD,
  PARA, SPOT, LYV, NYT) — SIC misroutes these to Software or Cable
- **17 Health Care tickers** — pharma (PFE, MRK, JNJ, LLY, ABBV, BMY,
  AMGN, GILD, BIIB, REGN, VRTX) + managed care (UNH, HUM, ELV, CI, CNC,
  MOH) — SIC routes pharma to chemicals, managed care to insurance
- **5 Information Technology tickers** — computer hardware (AAPL, DELL,
  HPE, HPQ, NTAP) — SIC says Industrials at the 2-digit level
- **3 Consumer Discretionary tickers** — autos (TSLA, F, GM)
- **6 Financials tickers** — payment processors (V, MA, PYPL, FIS, FI,
  GPN) — SIC routes them to IT via Software
- **2 Consumer Staples tickers** — drug retail (CVS, WBA) — SIC routes
  them to Discretionary

**Your review:**
1. Are any of these classifications wrong?
2. Are there OTHER high-AUM tickers we should add?
3. Replace `curated_by: data-team-2026Q2` with the reviewing analyst's name.

File: `config/silver/reference/ticker_gics_overrides/data.csv`
Each row carries the official S&P sub-industry code in `notes` for audit.

### 5b. `sic_gics_crosswalk` — 74 SIC major group → GICS sector rules

This is the default path. We hand-built it for every SIC major group SEC
uses. Each row has a `confidence` label:

- **49 high confidence** — clean 1-to-1 mappings (Banks → Financials,
  Oil & Gas → Energy). No review needed.
- **19 medium confidence** — the SIC group covers multiple GICS sectors;
  we picked the majority and added ticker-level overrides for the rest.
- **6 low confidence** — genuinely ambiguous (e.g. SIC 73 "Business
  Services" covers everything from META to Visa to staffing agencies).
  Documented in `notes`. **These six are the most important to review.**

**Your review:**
1. Look at the 6 `confidence: low` rows specifically. Are they sensible?
2. For the 19 `confidence: medium` rows: any of them mis-defaulting?

File: `config/silver/reference/sic_gics_crosswalk/data.csv`

### 5c. `gics_taxonomy` — the 11 GICS sectors

This is the **canonical taxonomy** verified against the S&P 2025 GICS
structure Excel file you shared. No edits expected — listed for
completeness.

File: `config/silver/reference/gics_taxonomy/data.csv`

---

## 6 · Coverage expectations

The Jira acceptance criterion is **< 15% of total exposure value goes
to "Unclassified"**. Anything more means our crosswalk / overrides are
incomplete for that quarter's holdings.

Cases that legitimately fall into "Unclassified":
- Foreign-domiciled ADRs that don't file with SEC
- Niche / delisted issuers whose SIC isn't in the crosswalk
- Misc / catch-all SIC codes (39, 89, 99)

**Your review:**
After the gold table is populated in dev, run the query in §7d. If
unclassified is over 15%, look at the top-AUM unclassified tickers
and add them to the override CSV.

---

## 7 · Queries to verify (run against dev `edgar_gold`)

Open ClickHouse / your BI tool and run these:

### 7a. Berkshire portfolio breakdown (smoke test)
```sql
SELECT gics_sector_name, gics_source, exposure_value_usd, exposure_pct
FROM edgar_gold.form_13f_gics_exposure
WHERE cik = '0001067983'
  AND report_period = (SELECT max(report_period) FROM edgar_gold.form_13f_gics_exposure)
ORDER BY exposure_value_usd DESC;
```
**Expected:** Financials + Consumer Staples + IT (via AAPL override) dominant.

### 7b. Provenance distribution across all managers
```sql
SELECT
    gics_source,
    count() AS rows,
    sum(exposure_value_usd) AS total_value,
    round(100.0 * sum(exposure_value_usd) /
          sum(sum(exposure_value_usd)) OVER (), 2) AS pct_of_total
FROM edgar_gold.form_13f_gics_exposure
WHERE report_period = (SELECT max(report_period) FROM edgar_gold.form_13f_gics_exposure)
GROUP BY gics_source ORDER BY total_value DESC;
```
**Expected:** `crosswalk` dominant (~70-85% of AUM), `override` modest
(~15-25%), `unclassified` < 15%.

### 7c. Sector mix across the industry (this quarter)
```sql
SELECT
    gics_sector_name,
    sum(exposure_value_usd) AS total_value_usd,
    round(100.0 * sum(exposure_value_usd) /
          sum(sum(exposure_value_usd)) OVER (), 2) AS pct_of_industry
FROM edgar_gold.form_13f_gics_exposure
WHERE report_period = (SELECT max(report_period) FROM edgar_gold.form_13f_gics_exposure)
GROUP BY gics_sector_name ORDER BY total_value_usd DESC;
```
**Expected:** Information Technology + Financials + Health Care lead.

### 7d. What's in "Unclassified" (the curation work-list)
```sql
SELECT
    h.ticker,
    h.issuer,
    sum(h.value_usd) AS aum_held_unclassified
FROM edgar_silver.form_13f_holdings h
WHERE h.report_period = (SELECT max(report_period) FROM edgar_gold.form_13f_gics_exposure)
  AND h.ticker NOT IN (SELECT ticker FROM edgar_silver.ticker_gics_overrides)
  AND h.ticker NOT IN (
      SELECT m.ticker FROM edgar_silver.company_master m
      WHERE m.processing_date = (SELECT max(processing_date) FROM edgar_silver.company_master)
        AND m.sic_major_group IN (SELECT sic_major_group FROM edgar_silver.sic_gics_crosswalk)
  )
GROUP BY h.ticker, h.issuer
ORDER BY aum_held_unclassified DESC
LIMIT 50;
```
**Expected:** The top of this list IS your curation work-list. If a
big-AUM ticker is here, it should be added to the override CSV.

---

## 8 · Timeline & rollout

| Step | Status | Owner |
|---|---|---|
| 1. Implementation in dev | ✅ Complete | engineering |
| 2. **Analyst review of overrides + crosswalk** | ⏳ **Pending — YOU** | product / analyst |
| 3. PR merge to main | ⏸ After review | engineering |
| 4. Staging deploy + smoke test | ⏸ After merge | engineering |
| 5. Production deploy | ⏸ After staging | engineering |
| 6. Product UI label "GICS Sector (estimated)" | ⏸ Separate ticket | product / frontend |

**No prod rollout until the overrides + crosswalk get analyst sign-off.**

---

## 9 · How to flag issues / contribute changes

The three reference CSVs are version-controlled. Edits flow through PRs:

1. Open `airflow-dag-configs` repo, branch off main
2. Edit `config/silver/reference/<table>/data.csv`
3. Open PR with title like `override: <TICKER> → <SECTOR> (<reason>)`
4. Engineering reviews + merges
5. Next scheduled DAG run picks up the change (no code deploy needed)

For high-priority changes (something visibly wrong in a customer demo),
ping engineering and we'll fast-track.

---

## Appendix · Where the data lives

| Layer | Database | Table | What it is |
|---|---|---|---|
| Bronze | `edgar` | `company_master_raw` | Raw weekly SEC data, Parquet in MinIO |
| Silver | `edgar_silver` | `company_master` | Cleaned CIK → ticker → SIC table |
| Silver | `edgar_silver` | `gics_taxonomy` | 11 GICS sectors (canonical) |
| Silver | `edgar_silver` | `sic_major_groups` | 83 SEC SIC codes |
| Silver | `edgar_silver` | `sic_gics_crosswalk` | 74 SIC → GICS mapping rules |
| Silver | `edgar_silver` | `ticker_gics_overrides` | 55 per-ticker overrides |
| **Gold** | **`edgar_gold`** | **`form_13f_gics_exposure`** | **What product queries** |

Refresh frequency: weekly (silver reference) + per-quarter (gold,
when new 13F filings arrive).
