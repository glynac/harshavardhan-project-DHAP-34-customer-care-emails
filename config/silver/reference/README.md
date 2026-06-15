# config/silver/reference/

Curated reference tables backed by CSVs committed to this repo.

## What lives here

Small lookup / mapping tables (~10 - 200 rows) whose source of truth is
a hand-edited CSV checked into version control. Examples:

| Table | Purpose |
|---|---|
| `gics_taxonomy` | 11 GICS sector codes -> names |
| `sic_major_groups` | 83 SEC SIC major group codes -> descriptions |
| `sic_gics_crosswalk` | curated SIC major group -> GICS sector mapping (~50 rows) |
| `ticker_gics_overrides` | per-ticker GICS sector overrides for issuers SIC misclassifies (~20 seed) |

These tables feed the gold layer's `form_13f_gics_exposure` enrichment.
See [the planning ticket](../../../README.md) for the broader context.

## How the pipeline works

```
1.  edit data.csv  (this repo)
        ↓
2.  git push to main
        ↓
3.  .github/workflows/sync-to-minio.yml runs:
        mc mirror config/ minio/airflow-configs/
        ↓
4.  silver DAG `silver_<source>_<table>` triggers on schedule
        ↓
5.  ClickHouse INSERT ... SELECT FROM s3('airflow-configs/.../data.csv')
        ↓
6.  edgar_silver.<table> updated in place (TRUNCATE + re-INSERT)
```

No filesystem mount, no pre-task. The CSV is already in MinIO by the
time the DAG runs because of step 3. The DAG generator's
`transformation_type: static_csv` does the rest.

## File layout (per table)

Each reference table is a directory with five files:

```
config/silver/reference/<table>/
├── schema.yaml        # ClickHouse table DDL spec (engine, columns, indexes)
├── dag.yaml           # silver DAG schedule + transformation_type: static_csv
├── query.sql          # SELECT body — must use `FROM csv_source` (generator-injected CTE)
├── tests.yaml         # data-quality assertions run after every refresh
└── data.csv           # the curated content; THIS is the source of truth
```

`data.csv` MUST have a header row matching the column names referenced
by query.sql. The DAG generator wraps the user's SELECT in a CTE backed
by `FROM s3(...)` with `CSVWithNames` format, which uses the header row
for column names.

## Writing a new reference table

1. Create the directory and the four config files. Copy
   [gics_taxonomy](./gics_taxonomy/) as a starting point — it's the
   simplest table and demonstrates every contract.
2. Add `data.csv` with a header row. Use UTF-8, comma-separated, no
   BOM. Quote fields containing commas or newlines.
3. Locally validate: `python -c "import yaml; yaml.safe_load(open('schema.yaml'))"`
4. Open a PR. CI runs `validate-configs.yml` which lints the YAML and
   checks the CSV against the column list in `schema.yaml`.
5. On merge to `main`, the sync-to-minio workflow uploads everything
   and the next scheduled silver DAG run refreshes the table.

## Curation workflow for the analyst-gated tables

Two of the tables are not mechanical lookups -- they encode editorial
judgement and need analyst review on every change:

### sic_gics_crosswalk

Maps SIC major group -> GICS sector. The initial CSV was LLM-drafted at
build time and audited by an analyst. Updates flow through a PR:

1. Edit `sic_gics_crosswalk/data.csv`.
2. Set the `confidence` column to `high` / `medium` / `low` based on
   how confident the assignment is. Most SIC groups map cleanly to one
   GICS sector; the gray ones (services, conglomerates) deserve a `low`
   so a future re-review can find them.
3. Fill `notes` for every `low` row with a one-sentence rationale.
4. PR description must include the source the analyst consulted
   (Bloomberg sector lookup, S&P GICS spec, etc.).

### ticker_gics_overrides

Per-ticker overrides for issuers whose SIC code points to the wrong
GICS sector (most often Communication Services issuers stuck in
Information Technology via SIC 7372). The seed list at launch covers
the highest-AUM cases. To grow it:

1. Identify a ticker whose `gics_sector_code` from the crosswalk is
   visibly wrong.
2. Add a row to `ticker_gics_overrides/data.csv` with `source`
   describing where the correct assignment came from (Bloomberg /
   issuer's own classification / SEC industry guide).
3. Set `curated_by` to your name and `curated_at` to today's UTC date.
4. PR title: `override: <TICKER> -> <SECTOR_CODE> (<reason>)`

Do NOT use Yahoo Finance or yfinance for sector lookups -- per the CTO
decision in the planning ticket, only authoritative sources are
acceptable here.
