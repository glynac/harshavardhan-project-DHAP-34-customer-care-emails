"""
Gold Layer Configuration Tests

Validates every Gold layer config folder against the expected 4-file structure:
  schema.yaml  — ClickHouse DDL, columns, engine, partitioning
  dag.yaml     — DAG scheduling and execution config
  query.sql    — Jinja2 SQL template (SELECT / WITH ... SELECT)
  tests.yaml   — Data quality assertions

Covers:
  - Required files exist
  - YAML syntax valid
  - schema.yaml: table, database='gold', engine, columns, partition/order
  - dag.yaml:    dag_id, schedule_interval, task_type
  - query.sql:   non-empty, has SELECT, has date macro ({{ ds }} or processing_date)
  - tests.yaml:  valid test definitions (name, query, severity)
  - ClickHouse DDL sanity: SummingMergeTree needs order_by
  - Materialized view config consistency
"""

from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).parent.parent
GOLD_DIR = REPO_ROOT / "config" / "gold"

# Valid ClickHouse engines for Gold layer (aggregation-optimised)
VALID_GOLD_ENGINES = {
    "MergeTree",
    "ReplacingMergeTree",
    "SummingMergeTree",
    "AggregatingMergeTree",
    "CollapsingMergeTree",
    "VersionedCollapsingMergeTree",
}

# Valid test severity levels
VALID_SEVERITIES = {"error", "warning", "info", "critical"}

# Valid task types for Gold DAGs
VALID_TASK_TYPES = {
    "sql",
    "materialized_view",
    "insert_select",
    "create_table",
    "full_refresh",
    "incremental",
    "clickhouse_transformation",  # ClickHouse-native transformation (Python + SQL)
    "hybrid",  # Mixed SQL preprocessing + Python computation
    "scheduled_insert",  # Full-refresh INSERT … SELECT with truncate_before_insert + post-OPTIMIZE FINAL
}

VALID_SCHEDULES = {
    "@daily",
    "@hourly",
    "@weekly",
    "@monthly",
    "@once",
    "dataset",
    "None",
    None,
}


def _load_yaml(path: Path) -> dict:
    with path.open() as fh:
        return yaml.safe_load(fh) or {}


def _gold_table_dirs() -> list[Path]:
    """All category/table_name subdirectories under config/gold/."""
    if not GOLD_DIR.exists():
        return []
    dirs = []
    for category_dir in GOLD_DIR.iterdir():
        if not category_dir.is_dir() or category_dir.name.startswith("_"):
            continue
        for table_dir in category_dir.iterdir():
            if table_dir.is_dir() and not table_dir.name.startswith("_"):
                dirs.append(table_dir)
    return dirs


def _table_id(p: Path) -> str:
    return str(p.relative_to(GOLD_DIR))


_TABLE_DIRS = _gold_table_dirs()


# ── Required files ────────────────────────────────────────────────────────────


@pytest.mark.gold
@pytest.mark.parametrize("table_dir", _TABLE_DIRS, ids=[_table_id(d) for d in _TABLE_DIRS])
def test_required_files_exist(table_dir: Path):
    """Every Gold table folder must have schema.yaml, dag.yaml, tests.yaml, and either
    query.sql (SQL transformation) or transform.py (Python/hybrid transformation)."""
    missing = [f for f in ("schema.yaml", "dag.yaml", "tests.yaml") if not (table_dir / f).exists()]
    # query.sql is optional when transform.py exists (Python/hybrid transformation pattern)
    if not (table_dir / "query.sql").exists() and not (table_dir / "transform.py").exists():
        missing.append("query.sql (or transform.py for Python transformations)")
    assert not missing, f"{_table_id(table_dir)}: missing required file(s): {', '.join(missing)}"


# ── YAML syntax ───────────────────────────────────────────────────────────────


@pytest.mark.gold
@pytest.mark.parametrize("table_dir", _TABLE_DIRS, ids=[_table_id(d) for d in _TABLE_DIRS])
def test_yaml_syntax_valid(table_dir: Path):
    for fname in ("schema.yaml", "dag.yaml", "tests.yaml"):
        fpath = table_dir / fname
        if not fpath.exists():
            continue
        try:
            data = _load_yaml(fpath)
            assert data is not None, f"{fname} is empty"
        except yaml.YAMLError as exc:
            pytest.fail(f"{_table_id(table_dir)}/{fname}: YAML parse error: {exc}")


# ── schema.yaml validation ────────────────────────────────────────────────────


@pytest.mark.gold
@pytest.mark.parametrize("table_dir", _TABLE_DIRS, ids=[_table_id(d) for d in _TABLE_DIRS])
def test_schema_required_fields(table_dir: Path):
    schema_path = table_dir / "schema.yaml"
    if not schema_path.exists():
        pytest.skip("schema.yaml missing (covered by test_required_files_exist)")
    schema = _load_yaml(schema_path)

    db = schema.get("database")
    # Default 'gold' OR domain-namespaced '<domain>_gold' (e.g. 'edgar_gold')
    # for first-class regulatory/external-source domains.
    assert db == "gold" or (isinstance(db, str) and db.endswith("_gold")), (
        f"{_table_id(table_dir)}: schema.yaml must have database='gold' or end with '_gold', got '{db}'"
    )
    assert "table" in schema, f"{_table_id(table_dir)}: schema.yaml missing 'table'"
    assert schema["table"], f"{_table_id(table_dir)}: schema.yaml table must be non-empty"


@pytest.mark.gold
@pytest.mark.parametrize("table_dir", _TABLE_DIRS, ids=[_table_id(d) for d in _TABLE_DIRS])
def test_schema_clickhouse_engine_valid(table_dir: Path):
    schema_path = table_dir / "schema.yaml"
    if not schema_path.exists():
        pytest.skip("schema.yaml missing")
    schema = _load_yaml(schema_path)
    ch_cfg = schema.get("clickhouse", {})
    engine = ch_cfg.get("engine")
    if engine is None:
        pytest.skip("no clickhouse.engine specified (using default)")
    assert engine in VALID_GOLD_ENGINES, (
        f"{_table_id(table_dir)}: invalid ClickHouse engine '{engine}'. Valid: {sorted(VALID_GOLD_ENGINES)}"
    )


@pytest.mark.gold
@pytest.mark.parametrize("table_dir", _TABLE_DIRS, ids=[_table_id(d) for d in _TABLE_DIRS])
def test_schema_summing_merge_tree_has_order_by(table_dir: Path):
    """SummingMergeTree and AggregatingMergeTree require order_by."""
    schema_path = table_dir / "schema.yaml"
    if not schema_path.exists():
        pytest.skip("schema.yaml missing")
    schema = _load_yaml(schema_path)
    ch_cfg = schema.get("clickhouse", {})
    engine = ch_cfg.get("engine", "")
    if engine not in ("SummingMergeTree", "AggregatingMergeTree"):
        pytest.skip(f"engine is {engine!r}, not a sum/agg engine")
    assert ch_cfg.get("order_by"), f"{_table_id(table_dir)}: {engine} requires clickhouse.order_by"


@pytest.mark.gold
@pytest.mark.parametrize("table_dir", _TABLE_DIRS, ids=[_table_id(d) for d in _TABLE_DIRS])
def test_schema_columns_defined(table_dir: Path):
    """schema.yaml must define at least one column."""
    schema_path = table_dir / "schema.yaml"
    if not schema_path.exists():
        pytest.skip("schema.yaml missing")
    schema = _load_yaml(schema_path)
    # Columns may live at top-level or under schema.columns
    cols = schema.get("columns") or schema.get("schema", {}).get("columns") or []
    assert cols, f"{_table_id(table_dir)}: schema.yaml must define at least one column"
    assert isinstance(cols, list), f"{_table_id(table_dir)}: schema columns must be a list"
    for i, col in enumerate(cols):
        assert "name" in col, f"{_table_id(table_dir)}: column[{i}] missing 'name'"
        assert "type" in col, f"{_table_id(table_dir)}: column '{col.get('name', i)}' missing 'type'"


@pytest.mark.gold
@pytest.mark.parametrize("table_dir", _TABLE_DIRS, ids=[_table_id(d) for d in _TABLE_DIRS])
def test_schema_materialized_view_consistency(table_dir: Path):
    """If materialized_view.enabled=true, name and source_table must be set."""
    schema_path = table_dir / "schema.yaml"
    if not schema_path.exists():
        pytest.skip("schema.yaml missing")
    schema = _load_yaml(schema_path)
    mv = schema.get("materialized_view", {})
    if not mv.get("enabled"):
        pytest.skip("materialized_view not enabled")
    assert mv.get("name"), f"{_table_id(table_dir)}: materialized_view.enabled=true requires 'name'"
    assert mv.get("source_table") or mv.get("to_table"), (
        f"{_table_id(table_dir)}: materialized_view requires 'source_table' or 'to_table'"
    )


# ── dag.yaml validation ───────────────────────────────────────────────────────


@pytest.mark.gold
@pytest.mark.parametrize("table_dir", _TABLE_DIRS, ids=[_table_id(d) for d in _TABLE_DIRS])
def test_dag_required_fields(table_dir: Path):
    dag_path = table_dir / "dag.yaml"
    if not dag_path.exists():
        pytest.skip("dag.yaml missing")
    dag = _load_yaml(dag_path)
    assert "dag_id" in dag, f"{_table_id(table_dir)}: dag.yaml missing 'dag_id'"
    assert dag["dag_id"], f"{_table_id(table_dir)}: dag.yaml dag_id must be non-empty"


@pytest.mark.gold
@pytest.mark.parametrize("table_dir", _TABLE_DIRS, ids=[_table_id(d) for d in _TABLE_DIRS])
def test_dag_id_starts_with_gold(table_dir: Path):
    dag_path = table_dir / "dag.yaml"
    if not dag_path.exists():
        pytest.skip("dag.yaml missing")
    dag = _load_yaml(dag_path)
    dag_id = dag.get("dag_id", "")
    assert dag_id.startswith("gold_"), f"{_table_id(table_dir)}: dag_id='{dag_id}' must start with 'gold_'"


@pytest.mark.gold
@pytest.mark.parametrize("table_dir", _TABLE_DIRS, ids=[_table_id(d) for d in _TABLE_DIRS])
def test_dag_task_type_valid(table_dir: Path):
    dag_path = table_dir / "dag.yaml"
    if not dag_path.exists():
        pytest.skip("dag.yaml missing")
    dag = _load_yaml(dag_path)
    task_type = dag.get("task", {}).get("task_type")
    if task_type is None:
        pytest.skip("task_type not specified (optional)")
    assert task_type in VALID_TASK_TYPES, (
        f"{_table_id(table_dir)}: invalid task_type='{task_type}'. Valid: {sorted(VALID_TASK_TYPES)}"
    )


# ── query.sql validation ──────────────────────────────────────────────────────


@pytest.mark.gold
@pytest.mark.parametrize("table_dir", _TABLE_DIRS, ids=[_table_id(d) for d in _TABLE_DIRS])
def test_query_sql_non_empty(table_dir: Path):
    sql_path = table_dir / "query.sql"
    if not sql_path.exists():
        pytest.skip("query.sql missing")
    content = sql_path.read_text().strip()
    assert content, f"{_table_id(table_dir)}: query.sql is empty"


@pytest.mark.gold
@pytest.mark.parametrize("table_dir", _TABLE_DIRS, ids=[_table_id(d) for d in _TABLE_DIRS])
def test_query_sql_has_select(table_dir: Path):
    sql_path = table_dir / "query.sql"
    if not sql_path.exists():
        pytest.skip("query.sql missing")
    content = sql_path.read_text().upper()
    assert "SELECT" in content, f"{_table_id(table_dir)}: query.sql must contain a SELECT statement"


@pytest.mark.gold
@pytest.mark.parametrize("table_dir", _TABLE_DIRS, ids=[_table_id(d) for d in _TABLE_DIRS])
def test_query_sql_has_date_macro(table_dir: Path):
    """Gold queries must reference a date variable for incremental processing."""
    sql_path = table_dir / "query.sql"
    if not sql_path.exists():
        pytest.skip("query.sql missing")
    content = sql_path.read_text()
    has_date = (
        "{{ ds }}" in content
        or "processing_date" in content.lower()
        or "{{ macros" in content
        or "execution_date" in content.lower()
        or "run_date" in content.lower()
    )
    assert has_date, (
        f"{_table_id(table_dir)}: query.sql must use a date variable "
        f"({{ ds }}, processing_date, etc.) for incremental loading"
    )


@pytest.mark.gold
@pytest.mark.parametrize("table_dir", _TABLE_DIRS, ids=[_table_id(d) for d in _TABLE_DIRS])
def test_query_sql_references_silver_or_bronze(table_dir: Path):
    """Gold queries should source from silver/bronze, not from gold (avoid circular deps)."""
    sql_path = table_dir / "query.sql"
    if not sql_path.exists():
        pytest.skip("query.sql missing")
    content = sql_path.read_text().lower()
    # Check FROM clauses reference expected upstream layers
    has_upstream = "_silver" in content or "silver." in content or "{{ source(" in content.lower() or "_raw" in content
    # If it only references gold tables, warn (but don't hard-fail — some Gold→Gold is OK)
    if not has_upstream and "gold." in content:
        pytest.skip(
            f"{_table_id(table_dir)}: query.sql references Gold tables (Gold→Gold "
            f"dependency — verify this is intentional)"
        )
    # At least some FROM clause required
    assert "from " in content, f"{_table_id(table_dir)}: query.sql has no FROM clause"


# ── tests.yaml validation ─────────────────────────────────────────────────────


@pytest.mark.gold
@pytest.mark.parametrize("table_dir", _TABLE_DIRS, ids=[_table_id(d) for d in _TABLE_DIRS])
def test_tests_yaml_structure(table_dir: Path):
    tests_path = table_dir / "tests.yaml"
    if not tests_path.exists():
        pytest.skip("tests.yaml missing")
    data = _load_yaml(tests_path)
    assert data, f"{_table_id(table_dir)}: tests.yaml is empty"

    tests_list = data.get("tests")
    if tests_list is None:
        pytest.skip("tests.yaml has no 'tests' key (different structure)")

    assert isinstance(tests_list, list), f"{_table_id(table_dir)}: tests.yaml 'tests' must be a list"

    for i, test in enumerate(tests_list):
        assert isinstance(test, dict), f"{_table_id(table_dir)}: test[{i}] must be a dict"
        assert "name" in test or "type" in test, f"{_table_id(table_dir)}: test[{i}] must have 'name' or 'type'"
        severity = test.get("severity", "error")
        assert severity in VALID_SEVERITIES, (
            f"{_table_id(table_dir)}: test[{i}] severity='{severity}' invalid. Valid: {sorted(VALID_SEVERITIES)}"
        )


@pytest.mark.gold
@pytest.mark.parametrize("table_dir", _TABLE_DIRS, ids=[_table_id(d) for d in _TABLE_DIRS])
def test_tests_yaml_has_non_empty_test(table_dir: Path):
    """Every Gold table must have at least one data quality test."""
    tests_path = table_dir / "tests.yaml"
    if not tests_path.exists():
        pytest.skip("tests.yaml missing (covered by test_required_files_exist)")
    data = _load_yaml(tests_path)
    tests_list = data.get("tests", [])
    assert tests_list, f"{_table_id(table_dir)}: tests.yaml must define at least one test"
