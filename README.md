# airflow-dag-configs

> **The configuration source-of-truth for the Glynac data platform.**  
> YAML configs, SQL queries, and backfill requests that drive all Airflow DAGs via MinIO.

[![CI: Validate Configs](https://github.com/Glynac-AI/airflow-dag-configs/actions/workflows/validate-configs.yml/badge.svg)](https://github.com/Glynac-AI/airflow-dag-configs/actions/workflows/validate-configs.yml)
[![CI: Sync to MinIO](https://github.com/Glynac-AI/airflow-dag-configs/actions/workflows/sync-to-minio.yml/badge.svg)](https://github.com/Glynac-AI/airflow-dag-configs/actions/workflows/sync-to-minio.yml)

---

## What This Repository Does

This repo is the **configuration layer** of the Glynac Medallion data platform. It stores:

| Content Type | Path | Purpose |
|---|---|---|
| **Bronze configs** | `config/bronze/{source}/{table}.yaml` | Define raw ingestion schema + validation |
| **Silver configs** | `config/silver/{source}/{table}/` | Define transformation SQL + schema + tests |
| **Gold configs** | `config/gold/{category}/{table}/` | Define analytics model + ClickHouse DDL |
| **SQL extractor configs** | `sql-extractor/{source}/` | Define Docker-based SQL extraction jobs |
| **Validation tests** | `tests/` | Config integrity tests (pytest) |

**All files are synced to MinIO** (`airflow-configs` bucket) via `sync-to-minio.yml` on every push to `main`. The DAG generators in [airflow-generated-dags](../airflow-generated-dags/) read these configs from MinIO to generate and run Airflow DAGs.

---

## Architecture: How Configs Flow to Production

```
  airflow-dag-configs (this repo)
          │
          │  push to main
          ▼
  sync-to-minio.yml
          │
          │  mc mirror config/ → MinIO/airflow-configs/
          ▼
  MinIO bucket: airflow-configs/
    ├── bronze/
    ├── silver/
    ├── gold/
    └── docker-jobs-configs/sql-extractor/
          │
          │  git-sync (every scheduler heartbeat)
          ▼
  airflow-generated-dags
    ├── silver_layer_dag_generator.py   ← reads silver/ from MinIO
    ├── gold_layer_dag_generator.py     ← reads gold/ from MinIO
    ├── bronze_layer_dag.py             ← reads bronze/ from MinIO
    └── timeline_pipeline_dag.py        ← reads timeline/ from MinIO
          │
          │  Airflow scheduler runs DAGs
          ▼
  ClickHouse (analytics DB) + MinIO (ORC files)
```

**Key principle:** Config changes in this repo → MinIO sync → DAG generator picks up → next DAG run uses new config. No DAG code changes needed for config updates.

---

## Directory Structure

```
airflow-dag-configs/
├── .github/
│   └── workflows/
│       ├── validate-configs.yml       ← YAML/SQL validation + pytest (all PRs)
│       ├── sync-to-minio.yml          ← Sync config/ + sql-extractor/ to MinIO (push main)
│       └── build-docker-jobs.yml      ← Auto-build job Docker images (push main)
│
├── config/
│   ├── global_config.yaml             ← Shared MinIO, ClickHouse, Airflow settings
│   ├── monitoring_config.yaml         ← Monitoring and alerting config
│   │
│   ├── bronze/                        ← Raw ingestion layer configs
│   │   ├── redtail/                   ← Per-source (Redtail CRM)
│   │   │   ├── account.yaml
│   │   │   ├── contact.yaml
│   │   │   ├── portfolio.yaml
│   │   │   └── … (12 tables)
│   │   ├── salesforce/                ← Per-source (Salesforce CRM)
│   │   │   └── … (7 tables)
│   │   ├── orion/                     ← Per-source (Orion financial platform)
│   │   │   └── … (23 tables)
│   │   └── mautic/                    ← Per-source (Mautic marketing)
│   │
│   ├── silver/                        ← Transformation layer configs
│   │   ├── _config_template.yaml      ← Auto-mode template (copy to add new)
│   │   ├── _transforms.yaml           ← Available transform definitions
│   │   ├── salesforce/
│   │   │   └── user/
│   │   │       ├── dag.yaml           ← DAG schedule + execution config
│   │   │       ├── schema.yaml        ← ClickHouse DDL schema
│   │   │       └── query.sql          ← SQL transformation query
│   │   ├── redtail/
│   │   │   └── {table}/
│   │   │       ├── tests.yaml         ← Data quality checks
│   │   │       └── …
│   │   ├── mautic/
│   │   │   └── leads/
│   │   │       └── config.yaml        ← Auto-mode: single file (schema inferred from Bronze)
│   │   └── orion/
│   │       └── transaction/
│   │           └── config.yaml
│   │
│   └── gold/                          ← Analytics layer configs
│       ├── salesforce-metrics/
│       │   ├── revenue_metrics/
│       │   │   ├── schema.yaml
│       │   │   ├── tests.yaml
│       │   │   └── transform.py
│       │   ├── customer_lifetime_value/
│       │   └── user_daily_metrics/
│       └── dimensions/
│           ├── dim_account/
│           └── dim_user/
│
├── sql-extractor/                     ← Docker-based SQL extraction jobs
│   ├── mautic/
│   │   ├── dag.yaml                   ← DAG config (shared across tasks)
│   │   ├── task_leads.yaml            ← Per-table extraction task
│   │   ├── task_companies.yaml
│   │   └── … (10+ tasks)
│   └── opencats/
│       └── dag.yaml
│
├── tests/                             ← Config validation tests
│   ├── requirements.txt               ← pytest, pyyaml (minimal)
│   ├── conftest.py
│   ├── test_config_validation.py      ← YAML/SQL/global config tests
│   ├── test_bronze_configs.py         ← Bronze schema + validation tests
│   └── test_silver_configs.py         ← Silver config structure tests
│
├── utils/                             ← Validation utilities
│   ├── __init__.py
│   └── validators.py                  ← ConfigValidator class (reusable)
│
└── README.md                          ← This file
```

---

## Config Types

### Bronze Layer (`config/bronze/{source}/{table}.yaml`)

Bronze configs define **raw data ingestion**: schema, source ORC paths, ClickHouse settings, and data quality checks.

**Key fields:**
```yaml
version: "1.0"
layer: bronze
database: redtail          # ClickHouse database name
view: account_raw          # ClickHouse view/table name

source:
  type: minio
  bucket: main-data
  path: redtail/account    # ORC files from Flink
  format: orc
  partitions:
    - name: glynac_organization_id
      type: String
    - name: processing_date
      type: Date

schema:
  mode: manual             # manual = explicit columns; auto = infer from ORC
  columns:
    - name: account_id
      type: Int32
      nullable: false
      description: "Primary account identifier"
      source: orc          # orc | partition | computed

validation:
  checks:
    - name: not_empty
      query: "SELECT count() > 0 FROM {database}.{table}"
      severity: error      # error | warning

metadata:
  owner: data-engineering
  contains_pii: true
  pii_fields: [account_number, account_name]
  data_classification: confidential
```

**Sources:** `redtail`, `salesforce`, `orion`, `mautic`

---

### Silver Layer (`config/silver/{source}/{table}/`)

Silver configs define **data transformation** from Bronze to Silver. Two modes:

#### Mode 1: Auto (Single File)
Schema inferred from Bronze. Minimal config needed:
```
config/silver/mautic/leads/config.yaml
```
```yaml
version: "1.0"
source:
  database: mautic
  table: leads_raw

target:
  database: mautic_silver
  table: leads

transforms:
  email:
    transform: clean_email
  created_at:
    transform: parse_date

dedupe:
  partition_by: [lead_id, processing_date]
  order_by: [processing_timestamp DESC]

filters:
  - "lead_id IS NOT NULL"

lookback_days: 90
```

#### Mode 2: Manual (Three Files)
Explicit schema + custom SQL:
```
config/silver/salesforce/user/
├── dag.yaml      ← DAG schedule and execution settings
├── schema.yaml   ← Full ClickHouse DDL with columns + engine
└── query.sql     ← Full transformation SQL (must filter by processing_date)
```

**dag.yaml:**
```yaml
version: "1.0"
dag:
  description: "Transform Salesforce user data to Silver"
  schedule_interval: "dataset"   # or "@daily", "0 6 * * *"
  catchup: false
  max_active_runs: 1
  default_args:
    owner: data-engineering
    retries: 3

task:
  task_type: clickhouse_transformation
  incremental:
    enabled: true
    strategy: partition_based
    partition_column: processing_date
    lookback_days: 90

dependencies:
  auto_detect: true
  check_strategy:
    - type: table_exists
    - type: has_data
    - type: freshness
      max_age_hours: 2
```

**schema.yaml:**
```yaml
table_name: user
database: salesforce_silver
engine: ReplacingMergeTree
engine_params:
  version_column: processing_timestamp
partition_by: toYYYYMM(processing_date)
order_by: [user_id, processing_date]

columns:
  - name: user_id
    type: String
    nullable: false
  - name: email
    type: String
    nullable: true
  - name: processing_date
    type: Date
    nullable: false
```

**query.sql:**
```sql
SELECT
    user_id,
    lower(trim(email))          AS email,
    processing_date,
    processing_timestamp
FROM salesforce.user_raw
WHERE processing_date = toDate('{{ ds }}')
  AND user_id IS NOT NULL
QUALIFY ROW_NUMBER() OVER (
    PARTITION BY user_id, processing_date
    ORDER BY processing_timestamp DESC
) = 1
```

---

### Gold Layer (`config/gold/{category}/{table}/`)

Gold configs define **analytics models** and dimension tables:

```
config/gold/salesforce-metrics/revenue_metrics/
├── schema.yaml    ← ClickHouse DDL
├── tests.yaml     ← Data quality checks
└── transform.py   ← Python transformation logic (optional)
```

---

### SQL Extractor (`sql-extractor/{source}/`)

SQL extractor configs define Docker-based extraction jobs that pull data from MySQL/PostgreSQL into MinIO (ORC format):

**dag.yaml:**
```yaml
dag_id: DOCKER__sql_extractor__mautic
description: "Extract Mautic database tables to MinIO (ORC format)"
schedule_interval: "0 2 * * *"
owner: data-platform
catchup: false
retries: 2
defaults:
  connection_id: mariadb_mautic
  environment:
    MINIO_ENDPOINT: "{{ var.value.MINIO_ENDPOINT }}"
    MINIO_BUCKET: "raw-data"
    DB_TYPE: "mysql"
    ORC_COMPRESSION: "snappy"
```

**task_{table}.yaml:**
```yaml
task_id: leads
table_name: leads
query: "SELECT * FROM leads WHERE updated_at >= :start_date"
incremental_column: updated_at
```

---

## CI/CD Workflows

Four automated workflows run on this repo:

### 1. `validate-configs.yml` — Config Validation
**Triggers:** Every PR and push to `main`, `develop`

- Runs `pytest` config validation tests (Bronze, Silver, Gold schemas)
- Validates YAML syntax on all config files
- Checks SQL files are non-empty and contain SQL keywords
- Blocks merge on failure

### 2. `sync-to-minio.yml` — Sync to MinIO
**Triggers:** Push to `main` (paths: `config/**`, `sql-extractor/**`)

- Syncs `config/` folder → MinIO `airflow-configs/` bucket
- Syncs `sql-extractor/` → MinIO `airflow-configs/docker-jobs-configs/sql-extractor/`
- Uses `mc mirror --overwrite --remove` (handles renames, deletions)
- Verifies sync with `mc ls`

### 3. `build-docker-jobs.yml` — Docker Image CI
**Triggers:** Push to `main` (paths: `docker-jobs/**`)

- Detects which Docker jobs changed (via `git diff`)
- Builds images for changed jobs only (content-hash based deduplication)
- Supports AUTO mode (generates Dockerfile from `config.yaml`) and MANUAL mode (uses provided `Dockerfile`)
- Pushes to Harbor registry with `:hash` and `:latest` tags
- Matrix strategy for parallel builds

### Workflow Summary

| Workflow | Trigger | Blocking | Runner |
|---|---|---|---|
| validate-configs.yml | All PRs + push | Yes | self-hosted |
| sync-to-minio.yml | Push to main | No | self-hosted |
| build-docker-jobs.yml | Push to main | No | self-hosted |

---

## GitHub Secrets Required

Configure in repository Settings → Secrets and variables → Actions:

### MinIO Secrets (Required)

| Secret | Description | Example |
|--------|-------------|---------|
| `MINIO_ENDPOINT` | MinIO server URL | `http://10.104.16.8:9000` |
| `MINIO_ACCESS_KEY` | MinIO access key | `minioadmin` |
| `MINIO_SECRET_KEY` | MinIO secret key | `minioadmin` |
| `MINIO_CONFIG_BUCKET` | Config bucket name (optional) | `airflow-configs` |

### GitHub Token (Auto-Injected)

`GITHUB_TOKEN` is automatically provided by GitHub Actions. No manual setup needed.

---

## Local Development

### Prerequisites

```bash
python 3.10+
pip install -r tests/requirements.txt   # pytest, pyyaml
mc (MinIO client)                        # for sync testing
```

### Validate Configs Locally

```bash
# Run all validation tests
cd airflow-dag-configs
pytest tests/ -v

# Run specific layer tests
pytest tests/test_bronze_configs.py -v
pytest tests/test_silver_configs.py -v
pytest tests/test_config_validation.py -v

# Validate YAML syntax on a single file
python -c "import yaml; print(yaml.safe_load(open('config/bronze/redtail/account.yaml')))"
```

### Sync to MinIO Locally

```bash
# Install mc
wget -q https://dl.min.io/client/mc/release/linux-amd64/mc -O /tmp/mc
chmod +x /tmp/mc && sudo mv /tmp/mc /usr/local/bin/mc

# Configure alias (use actual MinIO credentials)
mc alias set minio http://10.104.16.8:9000 minioadmin minioadmin

# Dry-run sync (see what would change)
mc mirror --overwrite --remove config/ minio/airflow-configs/ --dry-run

# Live sync
mc mirror --overwrite --remove config/ minio/airflow-configs/

# Verify
mc ls --recursive minio/airflow-configs/
```

---

## Adding New Configs

### New Bronze Table

1. Create `config/bronze/{source}/{table}.yaml`
2. Use the existing files as reference (e.g., `config/bronze/redtail/account.yaml`)
3. Required fields: `version`, `layer`, `database`, `view`, `source`, `schema.columns`
4. Run `pytest tests/test_bronze_configs.py -v` to validate
5. Push and verify sync to MinIO

### New Silver Table

**Auto mode** (recommended for most tables):
1. Create `config/silver/{source}/{table}/config.yaml`
2. Copy from `config/silver/_config_template.yaml`
3. Set `source.database`, `source.table`, `target.database`, `target.table`
4. Add `transforms`, `dedupe`, `filters`, `tests` as needed
5. Run `pytest tests/test_silver_configs.py -v`

**Manual mode** (for complex transforms or custom SQL):
1. Create `config/silver/{source}/{table}/dag.yaml`
2. Create `config/silver/{source}/{table}/schema.yaml`
3. Create `config/silver/{source}/{table}/query.sql`
   - SQL must filter by `processing_date = toDate('{{ ds }}')`
   - Use `QUALIFY ROW_NUMBER() OVER (...) = 1` for deduplication
4. Run `pytest tests/test_silver_configs.py -v`

### New SQL Extractor Job

1. Create `sql-extractor/{source}/dag.yaml` with DAG metadata and defaults
2. Create `sql-extractor/{source}/task_{table}.yaml` for each table
3. Verify sync path: `mc ls minio/airflow-configs/docker-jobs-configs/sql-extractor/`

---

## Data Sources

| Source | Type | Tables (Bronze) | Silver Tables |
|--------|------|-----------------|---------------|
| **Redtail** | CRM (Kafka/Flink) | 12 | 5 |
| **Salesforce** | CRM (REST API) | 7 | 1 |
| **Orion** | Financial (REST API) | 23 | 1 |
| **Mautic** | Marketing (MySQL) | 1 | 1 (sql-extractor) |
| **OpenCATS** | Recruitment (MySQL) | — | — (sql-extractor) |

---

## Available Silver Transforms

Defined in `config/silver/_transforms.yaml`:

| Transform | Input Type | Output | Use Case |
|-----------|-----------|--------|----------|
| `clean_string` | String | String | Trim whitespace, normalize encoding |
| `clean_email` | String | String | Lowercase, trim |
| `clean_phone` | String | String | Normalize phone format |
| `normalize_status` | String | String | Map to standard values |
| `normalize_boolean` | String/Int | UInt8 | Convert to 0/1 |
| `parse_money` | String | Decimal | Strip currency symbols, parse |
| `parse_percentage` | String | Float | Parse % values |
| `parse_date` | String | DateTime | ISO 8601 parsing |
| `parse_date_only` | String | Date | Extract date only |
| `safe_int` | String | Int32 | Coalesce null/empty to 0 |
| `safe_float` | String | Float64 | Coalesce null/empty to 0.0 |

---

## Relationship with airflow-generated-dags

```
airflow-dag-configs              airflow-generated-dags
       │                                  │
       │ MinIO: airflow-configs/          │ git-sync to Airflow
       └──────────────────────────────────►│
                                          │
                      bronze_layer_dag.py ◄─── reads config/bronze/
                      silver_layer_dag_generator.py ◄─── reads config/silver/
                      gold_layer_dag_generator.py ◄─── reads config/gold/
                      sql_extractor_dag.py ◄─── reads docker-jobs-configs/sql-extractor/
```

**When you change a config in this repo:**
1. Push to `main`
2. `sync-to-minio.yml` syncs within ~2 minutes
3. The DAG generator reads new config from MinIO on next scheduler tick
4. New DAG config takes effect on next run (no code deploy needed)

**When you need to change DAG logic** (not just config):
→ That change belongs in [airflow-generated-dags](../airflow-generated-dags/)

---

## CI/CD Health

| Check | Status | Details |
|---|---|---|
| Config validation | ✅ Blocking | YAML syntax, bronze/silver/gold schemas |
| MinIO sync | ✅ Automated | Push to main → immediate sync |
| Docker builds | ✅ Automated | Hash-based deduplication |
| Security scanning | ⚠️ Not configured | Planned: Phase 1 (see [Improvement Roadmap](../docs/cicd/airflow-dag-configs/11-IMPROVEMENT-ROADMAP.md)) |
| Test coverage | ⚠️ Not measured | Planned: Phase 2 |
| Linting | ⚠️ Not configured | Planned: Phase 2 |

**Current CI/CD Score: 5.5/10** | **Target: 8.0/10 by Q3 2026**  
See [Audit Report](../docs/cicd/airflow-dag-configs/10-AUDIT-REPORT.md) for full assessment.

---

## Troubleshooting

### MinIO Sync Failed

```bash
# Check MinIO connectivity
mc ping minio

# Test credentials
mc ls minio/airflow-configs/

# Re-run sync manually (use workflow_dispatch in GitHub Actions)
gh workflow run sync-to-minio.yml
```

### Config Not Picked Up by Airflow

1. Verify sync succeeded: `mc ls minio/airflow-configs/{bronze,silver,gold}/`
2. Check the DAG generator runs correctly (check airflow-generated-dags logs)
3. Confirm file path in MinIO matches what DAG generator expects
4. Check Airflow Variables for `MINIO_ENDPOINT`, `MINIO_ACCESS_KEY` etc.

### Validation Tests Failing

```bash
# Full verbose output
pytest tests/ -v --tb=long

# Specific test
pytest tests/test_bronze_configs.py::TestBronzeConfig::test_required_fields -v

# Check which file is failing
pytest tests/ -v --tb=short 2>&1 | grep FAILED
```

### SQL File Issues

```bash
# Find SQL files with no content
find config -name "*.sql" -empty

# Validate SQL file manually
python -c "
from pathlib import Path
sql = Path('config/silver/salesforce/user/query.sql').read_text()
keywords = ['SELECT', 'CREATE', 'INSERT', 'WITH']
assert any(k in sql.upper() for k in keywords), 'No SQL keywords found'
print('OK')
"
```

---

## Related Repositories

| Repository | Role | Relationship |
|------------|------|-------------|
| [airflow-generated-dags](../airflow-generated-dags/) | DAG generators + Airflow code | **Reads configs from MinIO** (this repo supplies configs) |
| [data-platform-infrastructure](../data-platform-infrastructure/) | Airflow VM, Nomad, base images | Provides the infrastructure that runs DAGs |
| [data-contracts](../data-contracts/) | Great Expectations suites | Validates data quality downstream |
| [airflow-custom-images](../airflow-custom-images/) | Per-job Docker images | Docker images used by sql-extractor jobs |
| [glynac-flink-config](../glynac-flink-config/) | Flink streaming jobs | Produces ORC files that Bronze configs read |

---

## Documentation

Full CI/CD documentation: [`docs/cicd/airflow-dag-configs/`](../docs/cicd/airflow-dag-configs/)

| Doc | Purpose |
|-----|---------|
| [Overview](../docs/cicd/airflow-dag-configs/01_overview.md) | System introduction |
| [Architecture](../docs/cicd/airflow-dag-configs/02_architecture.md) | Component diagram |
| [Workflow Anatomy](../docs/cicd/airflow-dag-configs/03_workflow_anatomy.md) | Step-by-step workflow |
| [Best Practices](../docs/cicd/airflow-dag-configs/14_best_practices.md) | YAML authoring guide |
| [Security](../docs/cicd/airflow-dag-configs/15_security.md) | Security guide |
| [Troubleshooting](../docs/cicd/airflow-dag-configs/13_troubleshooting.md) | Common failures |
| [Audit Report](../docs/cicd/airflow-dag-configs/10-AUDIT-REPORT.md) | CI/CD assessment |
| [Improvement Roadmap](../docs/cicd/airflow-dag-configs/11-IMPROVEMENT-ROADMAP.md) | 12-week improvement plan |

---

## License

Proprietary — Glynac AI
