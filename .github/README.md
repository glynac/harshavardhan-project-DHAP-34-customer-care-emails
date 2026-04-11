# CI/CD — airflow-dag-configs

> **Gold Standard 2026 | DevOpsSec Quality**
>
> 6 workflows, 23 total jobs, protecting the Glynac data platform config layer.

---

## How It Works

Every config change goes through a multi-stage validation pipeline before it reaches
Airflow. No human can bypass the gates — if CI fails, configs don't deploy.

```mermaid
flowchart LR
    DEV["Developer\npushes code"] --> PR["Pull Request"]

    PR --> VC["validate-configs.yml\n17 jobs · BLOCKING"]
    PR --> SS["security-scan.yml\nWhole-repo secrets"]
    PR --> CR["claude-review.yml\nAI review · advisory"]
    PR --> EB["execute-backfill.yml\n6 stages · validate + dry-run"]

    VC -->|"all blocking pass"| MERGE["Merge to main"]
    MERGE --> SYNC["sync-to-minio.yml\nDeploy to MinIO"]
    MERGE --> BUILD["build-docker-jobs.yml\nDocker images"]
    MERGE --> EXEC["execute-backfill.yml\nStage 5: trigger DAG runs"]

    SYNC --> AIRFLOW["Airflow reads\nupdated configs"]
    EXEC --> AIRFLOW

    style VC fill:#ff6b6b,color:#fff
    style MERGE fill:#a9e34b,color:#000
    style AIRFLOW fill:#74c0fc,color:#000
```

---

## Workflows at a Glance

| # | Workflow | File | Trigger | Jobs | Blocks Merge? |
|---|---------|------|---------|------|---------------|
| 1 | **Validate Configs** | `validate-configs.yml` | push/PR to config paths | 17 | YES (9 blocking) |
| 2 | **Execute Backfill** | `execute-backfill.yml` | push/PR to backfill_requests/ + dispatch | 6 | YES (blocks execution) |
| 3 | **Security Scan** | `security-scan.yml` | every push/PR + weekly | 1 | advisory |
| 4 | **Sync to MinIO** | `sync-to-minio.yml` | push to main (config paths) | 1 | post-merge only |
| 5 | **Build Docker Jobs** | `build-docker-jobs.yml` | push to main (docker-jobs/) | 3 | post-merge only |
| 6 | **Claude Review** | `claude-review.yml` | PR opened/updated | 2 | advisory |
| — | **Dependabot** | `dependabot.yml` | weekly (Monday 09:00 SGT) | — | creates PRs |

---

## 1. validate-configs.yml — Config Validation Pipeline

**The main gate.** All blocking jobs must pass before configs reach MinIO/Airflow.

```mermaid
flowchart TD
    TRIGGER(["Push / PR / Schedule / Dispatch"])
    TRIGGER --> D0

    D0["JOB 0 · detect-changes\nSets layer flags: has_bronze · has_silver · has_gold\nhas_sql · has_extractor · has_timeline · has_tests · has_utils"]

    D0 --> BLOCK

    subgraph BLOCK ["BLOCKING — must pass to merge"]
        direction TB

        subgraph ALWAYS_BLOCK ["Unconditional — every trigger"]
            J1["JOB 1\nsecurity-scan\ncred + IP scan"]
            J2["JOB 2\ncode-quality\nruff fmt + lint"]
            J3["JOB 3\nyaml-lint\nyamllint"]
            J4["JOB 4\nsql-validation\nsyntax · Jinja2\nno DROP TABLE"]
            J1 --> J5["JOB 5\nconfig-integrity\n1567+ tests"]
        end

        subgraph LAYER_BLOCK ["Layer-gated — only if layer changed"]
            J6["JOB 6\nbronze-tests"]
            J7["JOB 7\nsilver-tests\n954+ tests"]
            J8["JOB 8\ngold-tests"]
            J4 --> J9["JOB 9\nsql-tests"]
        end
    end

    BLOCK --> ADV

    subgraph ADV ["ADVISORY — visible, never block merge"]
        J10["JOB 10\nsql-extractor"]
        J11["JOB 11\ntimeline"]
        J5 --> J12["JOB 12\ngenerator-compat"]
        J13["JOB 13\nsast-scan\nbandit → SARIF"]
        J14["JOB 14\ntype-check\nmypy"]
    end

    ADV --> INF

    subgraph INF ["INFO — informational only"]
        J15["JOB 15\ncoverage\nPR only"]
        J16["JOB 16\nci-summary\nPR comment"]
    end

    style D0 fill:#a9e34b,color:#000
    style BLOCK fill:#fff0f0,stroke:#ff6b6b
    style ALWAYS_BLOCK fill:#ffe8e8,stroke:#ff6b6b
    style LAYER_BLOCK fill:#ffe8e8,stroke:#ff6b6b
    style ADV fill:#fff8f0,stroke:#ffa94d
    style INF fill:#f0f6ff,stroke:#74c0fc
    style J1 fill:#ff6b6b,color:#fff
    style J2 fill:#ff6b6b,color:#fff
    style J3 fill:#ff6b6b,color:#fff
    style J4 fill:#ff6b6b,color:#fff
    style J5 fill:#ff6b6b,color:#fff
    style J6 fill:#ff6b6b,color:#fff
    style J7 fill:#ff6b6b,color:#fff
    style J8 fill:#ff6b6b,color:#fff
    style J9 fill:#ff6b6b,color:#fff
    style J10 fill:#ffa94d,color:#000
    style J11 fill:#ffa94d,color:#000
    style J12 fill:#ffa94d,color:#000
    style J13 fill:#ffa94d,color:#000
    style J14 fill:#ffa94d,color:#000
    style J15 fill:#74c0fc,color:#000
    style J16 fill:#74c0fc,color:#000
```

### Smart Change Detection

Layer test jobs (6-12) skip their inner steps when the layer didn't change — but
the job still exits SUCCESS so required branch-protection checks stay green.

| Layer job | Runs when |
|-----------|-----------|
| bronze-tests | `config/bronze/**` OR `tests/**` OR `utils/**` changed |
| silver-tests | `config/silver/**` OR `tests/**` OR `utils/**` changed |
| gold-tests | `config/gold/**` OR `tests/**` OR `utils/**` changed |
| sql-tests | any `*.sql` file OR `tests/**` changed |
| sql-extractor-tests | `sql-extractor/**` OR `tests/**` OR `utils/**` changed |
| timeline-tests | `config/timeline/**` OR `tests/**` OR `utils/**` changed |
| generator-compat | `config/silver/**` OR `tests/**` changed |

### Branch Protection Required Checks

```
Validate Configs / Security Scan
Validate Configs / Code Quality
Validate Configs / YAML Lint
Validate Configs / SQL Validation
Validate Configs / Config Integrity
Validate Configs / Bronze Tests
Validate Configs / Silver Tests
Validate Configs / Gold Tests
Validate Configs / SQL Validation Tests
```

---

## 2. execute-backfill.yml — Backfill E2E Pipeline

**6-stage pipeline** covering the complete backfill lifecycle: detect, test, validate,
simulate, execute.

```mermaid
flowchart TD
    TRIGGER(["Push / PR / Dispatch\nbackfill_requests/**"])
    TRIGGER --> S1

    S1["STAGE 1 — DETECT\ndetect-backfill · 5 min\nFind changed YAML files → JSON array"]

    S1 --> S2

    subgraph S2 ["STAGE 2 — TEST · parallel · BLOCKING"]
        direction LR
        T1["unit-test\npytest -m backfill\nPer-file schema"]
        T2["integrity-test\npytest -m integrity\nCross-file rules"]
    end

    S2 -->|"both pass"| S3

    S3["STAGE 3 — VALIDATE · BLOCKING\nvalidate-backfill · matrix per file\nSchema · Security · Airflow pre-flight\nBF-TEST-* → pre-flight skipped"]

    S3 --> S4

    S4["STAGE 4 — DRY-RUN\ndry-run-backfill · matrix per file\nGET-only simulation · no DAG triggers\nPR → advisory · push → BLOCKING"]

    S4 --> GATE{Trigger?}

    GATE -->|PR| STOP["STAGE 5 SKIPPED\nNo execution on PR"]
    GATE -->|push / dispatch| S5

    S5["STAGE 5 — EXECUTE\nexecute-backfill · max-parallel: 1\nTrigger DAG runs → wait → webhook\nBF-TEST-* → auto-skipped"]

    style S1 fill:#a9e34b,color:#000
    style S2 fill:#fff0f0,stroke:#ff6b6b
    style T1 fill:#ff6b6b,color:#fff
    style T2 fill:#ff6b6b,color:#fff
    style S3 fill:#ff6b6b,color:#fff
    style S4 fill:#ffa94d,color:#000
    style STOP fill:#95a5a6,color:#fff
    style S5 fill:#cc5de8,color:#fff
```

### PR vs Push Behaviour

| Stage | PR | push to main | dispatch |
|-------|----|-------------|----------|
| 1 Detect | ✅ | ✅ | ✅ (all files) |
| 2 Unit + integrity test | ✅ **BLOCKING** | ✅ **BLOCKING** | ✅ **BLOCKING** |
| 3 Validate (schema/security/pre-flight) | ✅ **BLOCKING** | ✅ **BLOCKING** | ✅ **BLOCKING** |
| 4 Dry-run | ⚠️ advisory | ✅ **BLOCKING** | ✅ **BLOCKING** |
| 5 Execute | ❌ skipped | ✅ runs | ✅ runs |

### BF-TEST-* Safety

CI test fixtures (`BF-TEST-001`, `BF-TEST-START-001`, etc.) pass through schema and
integrity validation but **never** call the Airflow API for pre-flight or execution.

---

## 3. security-scan.yml — Whole-Repo Secret Detection

```mermaid
flowchart LR
    PUSH(["Every push / PR\n+ weekly schedule"]) --> DS["detect-secrets\nscan entire repo"]
    DS --> OUT{Secrets found?}
    OUT -->|no| PASS["✅ Pass"]
    OUT -->|yes| WARN["⚠️ Warning\n(advisory — never blocks merge)"]

    style DS fill:#ffa94d,color:#000
    style PASS fill:#a9e34b,color:#000
    style WARN fill:#ffa94d,color:#000
```

**Scope**: ALL files in the repo (not path-filtered).
**Distinct from** `validate-configs.yml` security-scan job which only covers `config/`, `sql-extractor/`, `backfill_requests/`.

---

## 4. sync-to-minio.yml — Config Deployment

```mermaid
flowchart LR
    MERGE(["Push to main\nconfig/** or sql-extractor/**"]) --> MC["mc mirror\n--overwrite --remove"]
    MC --> MINIO["MinIO\nairflow-configs bucket"]
    MINIO --> AIRFLOW["Airflow reads configs\nat DAG run time"]

    style MERGE fill:#a9e34b,color:#000
    style MINIO fill:#74c0fc,color:#000
    style AIRFLOW fill:#74c0fc,color:#000
```

**Key**: `--remove` flag makes MinIO an exact mirror of the repo. Renames and deletes are reflected.

**Secrets**: `MINIO_ENDPOINT`, `MINIO_ACCESS_KEY`, `MINIO_SECRET_KEY`, `MINIO_CONFIG_BUCKET`

---

## 5. build-docker-jobs.yml — Custom Image Builder

```mermaid
flowchart LR
    PUSH(["Push to main\ndocker-jobs/**"]) --> DETECT["detect-changes\ngit diff HEAD~1"]
    DETECT --> BUILD["build-jobs\nmatrix per changed job"]
    BUILD --> HASH{Image hash\nin Harbor?}
    HASH -->|yes| SKIP["Skip — cache hit"]
    HASH -->|no| PUSH_IMG["docker build + push\nHarbor registry"]

    style PUSH_IMG fill:#74c0fc,color:#000
    style SKIP fill:#95a5a6,color:#fff
```

**Hash-based caching**: image only rebuilds if `sha256sum` of source files changes.
**Two modes**: `AUTO` (config.yaml → generated Dockerfile) or `MANUAL` (hand-written Dockerfile).

---

## 6. claude-review.yml — AI-Assisted Review

```mermaid
flowchart LR
    PR(["PR opened / updated"]) --> WHO{Actor?}
    WHO -->|Dependabot| DEP["claude-dependency-review\nCheck import usage + CVEs\nPost @claude mention"]
    WHO -->|Human| CFG["claude-config-review\nDiff categorization\nPost @claude mention"]

    style DEP fill:#74c0fc,color:#000
    style CFG fill:#74c0fc,color:#000
```

**No API key needed** — uses Claude for GitHub App OAuth.
**Advisory only** — never added to branch protection.

---

## 7. Dependabot

Automated dependency updates via `dependabot.yml`:

| Ecosystem | Directory | Schedule | Notes |
|-----------|-----------|----------|-------|
| GitHub Actions | `/` | Weekly Monday 09:00 SGT | Action version bumps |
| pip (Python) | `/tests` | Weekly Monday 09:00 SGT | Test dependency updates |

**Guarded**: pytest major versions and sqlfluff minor versions are ignored (require manual review).

---

## End-to-End: PR Lifecycle

```mermaid
sequenceDiagram
    actor Dev as Developer
    participant GH as GitHub
    participant VC as validate-configs
    participant EB as execute-backfill
    participant SS as security-scan
    participant CR as claude-review
    participant MinIO
    participant Airflow

    Dev->>GH: Open PR (config or backfill change)

    par CI pipelines start
        GH->>VC: 17-job validation
        GH->>SS: Whole-repo secret scan
        GH->>CR: AI review (advisory)
        GH->>EB: Backfill validate + dry-run
    end

    VC-->>GH: ✅ All 9 blocking jobs pass
    EB-->>GH: ✅ Stages 1-4 pass (dry-run advisory)
    SS-->>GH: ✅ No secrets found
    CR-->>GH: AI review comment posted

    Dev->>GH: Merge PR to main

    par Post-merge
        GH->>MinIO: sync-to-minio (config mirror)
        GH->>EB: Stage 5: execute backfill (trigger DAGs)
    end

    MinIO->>Airflow: Configs available at next DAG run
    EB->>Airflow: Backfill DAG runs triggered
```

---

## What Blocks What?

| Failure | Impact |
|---------|--------|
| security-scan (validate-configs) | ❌ Merge blocked |
| code-quality | ❌ Merge blocked |
| yaml-lint | ❌ Merge blocked |
| sql-validation | ❌ Merge blocked |
| config-integrity | ❌ Merge blocked |
| bronze / silver / gold-tests | ❌ Merge blocked |
| sql-tests | ❌ Merge blocked |
| sast-scan / type-check | ⚠️ Advisory — merge allowed |
| extractor / timeline / generator | ⚠️ Advisory — merge allowed |
| security-scan (whole-repo) | ⚠️ Advisory — merge allowed |
| claude-review | ⚠️ Advisory — merge allowed |
| backfill unit-test / integrity-test | ❌ Execution blocked |
| backfill validate / dry-run (push) | ❌ Execution blocked |
| backfill dry-run (PR) | ⚠️ Advisory — merge allowed |

---

## Secrets Required

| Secret | Used by | Purpose |
|--------|---------|---------|
| `GITHUB_TOKEN` | all workflows | Auto-injected, PR comments, SARIF upload |
| `MINIO_ENDPOINT` | sync-to-minio | MinIO server address |
| `MINIO_ACCESS_KEY` | sync-to-minio | MinIO access credential |
| `MINIO_SECRET_KEY` | sync-to-minio | MinIO secret credential |
| `MINIO_CONFIG_BUCKET` | sync-to-minio | Target bucket name |
| `AIRFLOW_URL` | execute-backfill | Airflow webserver URL |
| `AIRFLOW_USERNAME` | execute-backfill | Airflow API username |
| `AIRFLOW_PASSWORD` | execute-backfill | Airflow API password |

---

## Runner & Environment

| Setting | Value |
|---------|-------|
| Runner | `self-hosted` (Glynac runner, Harbor + MinIO + Airflow access) |
| Python | 3.11 |
| pip cache | `/tmp/pip-cache-dag-configs` |
| Artifact retention | 30 days |
| Concurrency | cancel-in-progress per ref (except sync-to-minio + execute push) |

---

## Documentation

Full CI/CD documentation lives in:

```
docs/cicd/airflow-dag-configs/
├── 21_execution_overview.md   ← high-level overview (start here)
├── 20_execution_graphs.md     ← step-level detail with Mermaid
├── 02_architecture.md         ← full architecture + dependency graphs
├── 16_job_reference.md        ← per-job reference (all 17 jobs)
├── 13_troubleshooting.md      ← failure diagnosis + local debug
├── 15_security.md             ← 4-layer security model
└── README.md                  ← index + quick navigation
```

Backfill-specific deep dive:

```
docs/Backfill/05_cicd_pipeline.md  ← 6-stage pipeline architecture
```
