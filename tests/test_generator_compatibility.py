"""
Generator Compatibility Tests

These tests verify that configs in airflow-dag-configs are compatible
with the DAG generators in airflow-generated-dags/dags/generated/:

  - bronze_layer_dag.py      → config/bronze/{source}/{table}.yaml
  - silver_layer_dag_generator.py → config/silver/{source}/{table}/
  - gold_layer_dag_generator.py   → config/gold/{category}/{table}/
  - docker_jobs_generator.py      → sql-extractor/{source}/
  - timeline_pipeline_dag.py      → config/timeline/

This is a DRY-RUN compatibility check — no Airflow/MinIO/ClickHouse
connections are made. Tests validate config structure matches what each
generator actually reads at runtime.

All tests are marked @pytest.mark.generator and skip gracefully if the
generator repo is unavailable (CI/CD: advisory only, not blocking).
"""

import re
import pytest
import yaml
from pathlib import Path
from typing import Any

REPO_ROOT  = Path(__file__).parent.parent
CONFIG_DIR = REPO_ROOT / "config"
BRONZE_DIR = CONFIG_DIR / "bronze"
SILVER_DIR = CONFIG_DIR / "silver"
GOLD_DIR   = CONFIG_DIR / "gold"
TL_DIR     = CONFIG_DIR / "timeline"
SQL_EXT    = REPO_ROOT / "sql-extractor"


def _load_yaml(path: Path) -> dict[str, Any]:
    with path.open() as fh:
        return yaml.safe_load(fh) or {}


def _file_id(p: Path) -> str:
    return str(p.relative_to(REPO_ROOT))


# ── Bronze generator compatibility ───────────────────────────────────────────
#
# bronze_layer_dag.py expects per-table YAML with:
#   - database: str (required)
#   - view | table: str (required)
#   - source.path: str (required)
#   - source.format: str (optional, default: orc)
#   - schema_detection.type: 'auto' | 'manual' (optional)
#   - columns: list (required if schema_detection.type = 'manual')
#   - clickhouse.engine: str (optional)

@pytest.mark.generator
class TestBronzeGeneratorCompatibility:
    """Config structure matches what bronze_layer_dag.py reads at runtime."""

    _BRONZE_FILES = sorted(BRONZE_DIR.rglob("*.yaml")) if BRONZE_DIR.exists() else []

    @pytest.mark.parametrize("yaml_file", _BRONZE_FILES,
                             ids=[str(f.name) for f in _BRONZE_FILES])
    def test_database_field_is_string(self, yaml_file: Path):
        cfg = _load_yaml(yaml_file)
        db = cfg.get("database")
        assert isinstance(db, str) and db, (
            f"{_file_id(yaml_file)}: 'database' must be a non-empty string "
            f"(bronze_layer_dag.py uses it as ClickHouse database name)"
        )

    @pytest.mark.parametrize("yaml_file", _BRONZE_FILES,
                             ids=[str(f.name) for f in _BRONZE_FILES])
    def test_view_or_table_is_string(self, yaml_file: Path):
        cfg  = _load_yaml(yaml_file)
        name = cfg.get("view") or cfg.get("table")
        assert isinstance(name, str) and name, (
            f"{_file_id(yaml_file)}: 'view' or 'table' must be a non-empty string"
        )

    @pytest.mark.parametrize("yaml_file", _BRONZE_FILES,
                             ids=[str(f.name) for f in _BRONZE_FILES])
    def test_source_path_present(self, yaml_file: Path):
        cfg  = _load_yaml(yaml_file)
        src  = cfg.get("source", {})
        path = src.get("path") or src.get("bucket")
        assert path, (
            f"{_file_id(yaml_file)}: source.path (or source.bucket) required — "
            f"bronze_layer_dag.py uses this for the S3 URL"
        )

    @pytest.mark.parametrize("yaml_file", _BRONZE_FILES,
                             ids=[str(f.name) for f in _BRONZE_FILES])
    def test_manual_schema_detection_has_columns(self, yaml_file: Path):
        cfg = _load_yaml(yaml_file)
        sd  = cfg.get("schema_detection", {})
        if sd.get("type") != "manual":
            pytest.skip("auto-detect mode")
        cols = cfg.get("columns") or cfg.get("schema", {}).get("columns") or []
        assert cols, (
            f"{_file_id(yaml_file)}: schema_detection.type=manual requires "
            f"'columns' list (bronze_layer_dag.py reads it to build DDL)"
        )

    @pytest.mark.parametrize("yaml_file", _BRONZE_FILES,
                             ids=[str(f.name) for f in _BRONZE_FILES])
    def test_hive_partitions_are_list(self, yaml_file: Path):
        cfg = _load_yaml(yaml_file)
        hp  = cfg.get("hive_partitions") or cfg.get("partitions")
        if hp is None:
            pytest.skip("no hive_partitions")
        assert isinstance(hp, list), (
            f"{_file_id(yaml_file)}: hive_partitions must be a list "
            f"(bronze_layer_dag.py iterates over it)"
        )


# ── Silver generator compatibility ────────────────────────────────────────────
#
# silver_layer_dag_generator.py expects:
#   AUTO mode  (config.yaml):
#     - source.database + source.table: str (required)
#     - target.database + target.table: str (required)
#     - task.incremental.partition_column: str (optional)
#     - dedupe.partition_by: list, dedupe.order_by: list (optional)
#   MANUAL mode (dag.yaml + query.sql + schema.yaml):
#     - dag.yaml: name/dag_id + schedule
#     - schema.yaml: columns list
#     - query.sql: non-empty SQL with {{ ds }} or processing_date

def _silver_table_dirs() -> list[Path]:
    if not SILVER_DIR.exists():
        return []
    dirs = []
    for src in SILVER_DIR.iterdir():
        if src.is_dir() and not src.name.startswith("_"):
            for tbl in src.iterdir():
                if tbl.is_dir() and not tbl.name.startswith("_"):
                    dirs.append(tbl)
    return dirs


@pytest.mark.generator
class TestSilverGeneratorCompatibility:

    _TABLE_DIRS = _silver_table_dirs()

    def _detect_mode(self, table_dir: Path) -> str:
        if (table_dir / "config.yaml").exists() and not (table_dir / "query.sql").exists():
            return "auto"
        if (table_dir / "query.sql").exists():
            return "manual"
        return "auto"

    def _dir_id(self, d: Path) -> str:
        return str(d.relative_to(SILVER_DIR))

    @pytest.mark.parametrize("table_dir", _TABLE_DIRS,
                             ids=[str(d.relative_to(SILVER_DIR)) for d in _TABLE_DIRS])
    def test_auto_mode_source_fields(self, table_dir: Path):
        if self._detect_mode(table_dir) != "auto":
            pytest.skip("manual mode")
        cfg = _load_yaml(table_dir / "config.yaml")
        src = cfg.get("source", {})
        assert src.get("database"), (
            f"{self._dir_id(table_dir)}: source.database required for AUTO mode "
            f"(silver_layer_dag_generator reads it to query Bronze)"
        )
        assert src.get("table"), (
            f"{self._dir_id(table_dir)}: source.table required for AUTO mode"
        )

    @pytest.mark.parametrize("table_dir", _TABLE_DIRS,
                             ids=[str(d.relative_to(SILVER_DIR)) for d in _TABLE_DIRS])
    def test_auto_mode_target_fields(self, table_dir: Path):
        if self._detect_mode(table_dir) != "auto":
            pytest.skip("manual mode")
        cfg = _load_yaml(table_dir / "config.yaml")
        tgt = cfg.get("target", {})
        assert tgt.get("database"), (
            f"{self._dir_id(table_dir)}: target.database required for AUTO mode"
        )
        assert tgt.get("table"), (
            f"{self._dir_id(table_dir)}: target.table required for AUTO mode"
        )

    @pytest.mark.parametrize("table_dir", _TABLE_DIRS,
                             ids=[str(d.relative_to(SILVER_DIR)) for d in _TABLE_DIRS])
    def test_auto_mode_dedupe_fields_consistent(self, table_dir: Path):
        """If dedupe is set, both partition_by and order_by must be lists."""
        if self._detect_mode(table_dir) != "auto":
            pytest.skip("manual mode")
        cfg    = _load_yaml(table_dir / "config.yaml")
        dedupe = cfg.get("dedupe", {})
        if not dedupe:
            pytest.skip("no dedupe config")
        assert isinstance(dedupe.get("partition_by"), list), (
            f"{self._dir_id(table_dir)}: dedupe.partition_by must be a list "
            f"(silver_layer_dag_generator reads it for QUALIFY ROW_NUMBER)"
        )
        assert isinstance(dedupe.get("order_by"), list), (
            f"{self._dir_id(table_dir)}: dedupe.order_by must be a list"
        )

    @pytest.mark.parametrize("table_dir", _TABLE_DIRS,
                             ids=[str(d.relative_to(SILVER_DIR)) for d in _TABLE_DIRS])
    def test_manual_mode_dag_has_name(self, table_dir: Path):
        if self._detect_mode(table_dir) != "manual":
            pytest.skip("auto mode")
        dag_path = table_dir / "dag.yaml"
        if not dag_path.exists():
            pytest.skip("no dag.yaml")
        dag = _load_yaml(dag_path)
        # Accept top-level name/dag_id OR nested dag.dag_id/dag.name.
        # When none is present, silver_layer_dag_generator auto-derives the dag_id
        # from the folder path (e.g. silver/microsoft/calendar_event → silver_microsoft_calendar_event).
        name = (
            dag.get("name")
            or dag.get("dag_id")
            or dag.get("dag", {}).get("dag_id")
            or dag.get("dag", {}).get("name")
        )
        if not name:
            # Folder-path derivation requires at minimum a 'dag:' block
            assert "dag" in dag, (
                f"{self._dir_id(table_dir)}: dag.yaml must have 'name', 'dag_id', "
                f"'dag.dag_id', or a 'dag:' block (generator derives dag_id from folder path)"
            )

    @pytest.mark.parametrize("table_dir", _TABLE_DIRS,
                             ids=[str(d.relative_to(SILVER_DIR)) for d in _TABLE_DIRS])
    def test_manual_mode_schema_columns_typed(self, table_dir: Path):
        if self._detect_mode(table_dir) != "manual":
            pytest.skip("auto mode")
        schema_path = table_dir / "schema.yaml"
        if not schema_path.exists():
            pytest.skip("no schema.yaml")
        schema = _load_yaml(schema_path)
        cols   = schema.get("columns", [])
        for i, col in enumerate(cols):
            assert "type" in col, (
                f"{self._dir_id(table_dir)}: schema.yaml column[{i}] "
                f"(name='{col.get('name', '?')}') missing 'type' — "
                f"silver_layer_dag_generator uses it to build CREATE TABLE DDL"
            )


# ── Gold generator compatibility ──────────────────────────────────────────────
#
# gold_layer_dag_generator.py expects:
#   - dag.yaml: dag_id, schedule_interval (cron or @daily etc.)
#   - schema.yaml: database='gold', table, clickhouse.engine, columns
#   - query.sql: Jinja2 SQL template with {{ ds }}
#   - schedule must be valid 5-field cron, @-expression, or 'dataset'

_GOLD_CRON_RE = re.compile(
    r"^(@daily|@hourly|@weekly|@monthly|@once|dataset|None"
    r"|[0-9*,\-/]+ [0-9*,\-/]+ [0-9*,\-/]+ [0-9*,\-/]+ [0-9*,\-/]+)$"
)


def _gold_table_dirs() -> list[Path]:
    if not GOLD_DIR.exists():
        return []
    dirs = []
    for cat in GOLD_DIR.iterdir():
        if cat.is_dir() and not cat.name.startswith("_"):
            for tbl in cat.iterdir():
                if tbl.is_dir() and not tbl.name.startswith("_"):
                    dirs.append(tbl)
    return dirs


@pytest.mark.generator
class TestGoldGeneratorCompatibility:

    _TABLE_DIRS = _gold_table_dirs()

    def _dir_id(self, d: Path) -> str:
        return str(d.relative_to(GOLD_DIR))

    @pytest.mark.parametrize("table_dir", _TABLE_DIRS,
                             ids=[str(d.relative_to(GOLD_DIR)) for d in _TABLE_DIRS])
    def test_dag_schedule_parseable(self, table_dir: Path):
        dag_path = table_dir / "dag.yaml"
        if not dag_path.exists():
            pytest.skip("no dag.yaml")
        dag      = _load_yaml(dag_path)
        schedule = str(dag.get("schedule_interval", "@daily"))
        assert _GOLD_CRON_RE.match(schedule), (
            f"{self._dir_id(table_dir)}: schedule_interval='{schedule}' "
            f"is not parseable by gold_layer_dag_generator.validate_schedule_interval()"
        )

    @pytest.mark.parametrize("table_dir", _TABLE_DIRS,
                             ids=[str(d.relative_to(GOLD_DIR)) for d in _TABLE_DIRS])
    def test_schema_database_is_gold(self, table_dir: Path):
        schema_path = table_dir / "schema.yaml"
        if not schema_path.exists():
            pytest.skip("no schema.yaml")
        schema = _load_yaml(schema_path)
        assert schema.get("database") == "gold", (
            f"{self._dir_id(table_dir)}: schema.yaml database must be 'gold' "
            f"(gold_layer_dag_generator.generate_table_ddl() uses it)"
        )

    @pytest.mark.parametrize("table_dir", _TABLE_DIRS,
                             ids=[str(d.relative_to(GOLD_DIR)) for d in _TABLE_DIRS])
    def test_external_dependencies_have_dag_id(self, table_dir: Path):
        dag_path = table_dir / "dag.yaml"
        if not dag_path.exists():
            pytest.skip("no dag.yaml")
        dag     = _load_yaml(dag_path)
        ext_deps = dag.get("external_dependencies", [])
        for i, dep in enumerate(ext_deps):
            assert dep.get("dag_id"), (
                f"{self._dir_id(table_dir)}: external_dependencies[{i}] missing "
                f"'dag_id' — gold_layer_dag_generator.create_external_task_sensors() "
                f"requires it"
            )


# ── SQL extractor generator compatibility ─────────────────────────────────────
#
# docker_jobs_generator.py expects:
#   - sql-extractor/{source}/dag.yaml: dag_id, schedule_interval, defaults.connection_id
#   - sql-extractor/{source}/task_*.yaml: task_id, job_name, environment.TABLE_NAME

@pytest.mark.generator
class TestDockerJobsGeneratorCompatibility:

    _SOURCE_DIRS = [
        d for d in SQL_EXT.iterdir()
        if d.is_dir() and not d.name.startswith("_")
    ] if SQL_EXT.exists() else []

    def _dir_id(self, d: Path) -> str:
        return d.name

    @pytest.mark.parametrize("source_dir", _SOURCE_DIRS,
                             ids=[d.name for d in _SOURCE_DIRS])
    def test_dag_has_connection_id(self, source_dir: Path):
        dag_path = source_dir / "dag.yaml"
        if not dag_path.exists():
            pytest.skip("no dag.yaml")
        dag     = _load_yaml(dag_path)
        conn_id = dag.get("defaults", {}).get("connection_id", "")
        assert conn_id, (
            f"{source_dir.name}/dag.yaml: defaults.connection_id is required — "
            f"docker_jobs_generator uses it to set the DB connection for each task"
        )

    @pytest.mark.parametrize("source_dir", _SOURCE_DIRS,
                             ids=[d.name for d in _SOURCE_DIRS])
    def test_task_files_have_job_name(self, source_dir: Path):
        task_files = list(source_dir.glob("task_*.yaml"))
        for tf in task_files:
            cfg = _load_yaml(tf)
            assert cfg.get("job_name"), (
                f"{source_dir.name}/{tf.name}: job_name is required — "
                f"docker_jobs_generator uses it to look up the Docker image"
            )


# ── Timeline generator compatibility ──────────────────────────────────────────
#
# timeline_pipeline_dag.py expects:
#   - config/timeline/providers/{provider}/sources/*.yaml
#   - Each source must be readable YAML (no Airflow parse-time errors)

@pytest.mark.generator
def test_timeline_source_files_parseable():
    if not TL_DIR.exists():
        pytest.skip("timeline dir missing")
    providers_dir = TL_DIR / "providers"
    if not providers_dir.exists():
        pytest.skip("timeline/providers dir missing")

    errors = []
    for yaml_file in providers_dir.rglob("sources/*.yaml"):
        try:
            cfg = _load_yaml(yaml_file)
            if not isinstance(cfg, dict):
                errors.append(f"  {yaml_file.relative_to(REPO_ROOT)}: not a dict")
        except yaml.YAMLError as exc:
            errors.append(f"  {yaml_file.relative_to(REPO_ROOT)}: {exc}")

    assert not errors, (
        "Timeline source files unreadable by timeline_pipeline_dag.py:\n"
        + "\n".join(errors)
    )


@pytest.mark.generator
def test_timeline_defaults_parseable():
    defaults = TL_DIR / "defaults.yaml"
    if not defaults.exists():
        pytest.skip("defaults.yaml missing")
    try:
        cfg = _load_yaml(defaults)
        assert isinstance(cfg, dict), "defaults.yaml must be a dict"
    except yaml.YAMLError as exc:
        pytest.fail(f"timeline/defaults.yaml: YAML error: {exc}")
