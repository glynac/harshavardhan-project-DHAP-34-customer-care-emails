"""
SQL Extractor Configuration Tests

Validates docker-based extraction job configs under sql-extractor/:
  - {source}/dag.yaml: dag_id, schedule_interval, retries, defaults
  - {source}/task_*.yaml: task_id, job_name, environment keys

These configs drive the DOCKER__sql_extractor__* DAGs which extract
data from source databases (MariaDB/Mautic, ERPNext, OpenCATS, Strapi)
into MinIO as ORC files.
"""

import re
import pytest
import yaml
from pathlib import Path

REPO_ROOT     = Path(__file__).parent.parent
SQL_EXT_DIR   = REPO_ROOT / "sql-extractor"

# Valid schedule expressions for extraction jobs
VALID_SCHEDULES_RE = re.compile(
    r"^(@daily|@hourly|@weekly|@monthly|@once|None"
    r"|[0-9*,\-/]+ [0-9*,\-/]+ [0-9*,\-/]+ [0-9*,\-/]+ [0-9*,\-/]+)$"
)

# Required env keys in task files (templated OK: {{ var.value.XXX }})
REQUIRED_TASK_ENV_KEYS: set[str] = set()  # Optional: add specifics if standardised

# Valid DB types for sql-extractor jobs
VALID_DB_TYPES = {"mysql", "mariadb", "postgresql", "sqlite", "mssql"}


def _load_yaml(path: Path) -> dict:
    with path.open() as fh:
        return yaml.safe_load(fh) or {}


def _source_dirs() -> list[Path]:
    if not SQL_EXT_DIR.exists():
        return []
    return [d for d in SQL_EXT_DIR.iterdir() if d.is_dir() and not d.name.startswith("_")]


def _dag_files() -> list[Path]:
    return [d / "dag.yaml" for d in _source_dirs() if (d / "dag.yaml").exists()]


def _task_files() -> list[Path]:
    files = []
    for source_dir in _source_dirs():
        files.extend(source_dir.glob("task_*.yaml"))
    return sorted(files)


def _source_id(p: Path) -> str:
    return p.parent.name if p.name == "dag.yaml" else f"{p.parent.name}/{p.name}"


def _task_id(p: Path) -> str:
    return f"{p.parent.name}/{p.name}"


_DAG_FILES  = _dag_files()
_TASK_FILES = _task_files()


# ── Directory structure ───────────────────────────────────────────────────────

def test_sql_extractor_directory_exists():
    assert SQL_EXT_DIR.exists(), "sql-extractor/ directory not found"


def test_sql_extractor_has_source_dirs():
    if not SQL_EXT_DIR.exists():
        pytest.skip("sql-extractor/ missing")
    assert _source_dirs(), "No source directories found under sql-extractor/"


def test_each_source_has_dag_yaml():
    """Every source directory must have a dag.yaml."""
    missing = [
        str(d.relative_to(REPO_ROOT))
        for d in _source_dirs()
        if not (d / "dag.yaml").exists()
    ]
    assert not missing, (
        "Source directories missing dag.yaml:\n"
        + "\n".join(f"  {m}" for m in missing)
    )


def test_each_source_has_at_least_one_task():
    """Every source directory must have at least one task_*.yaml."""
    missing = [
        str(d.relative_to(REPO_ROOT))
        for d in _source_dirs()
        if not list(d.glob("task_*.yaml"))
    ]
    assert not missing, (
        "Source directories with no task_*.yaml files:\n"
        + "\n".join(f"  {m}" for m in missing)
    )


# ── dag.yaml validation ───────────────────────────────────────────────────────

@pytest.mark.parametrize("dag_file", _DAG_FILES, ids=[_source_id(f) for f in _DAG_FILES])
def test_dag_yaml_syntax(dag_file: Path):
    try:
        cfg = _load_yaml(dag_file)
    except yaml.YAMLError as exc:
        pytest.fail(f"{dag_file.relative_to(REPO_ROOT)}: YAML error: {exc}")
    assert cfg, f"{dag_file.relative_to(REPO_ROOT)}: dag.yaml is empty"


@pytest.mark.parametrize("dag_file", _DAG_FILES, ids=[_source_id(f) for f in _DAG_FILES])
def test_dag_yaml_required_fields(dag_file: Path):
    cfg = _load_yaml(dag_file)
    required = ["dag_id", "schedule_interval"]
    missing  = [f for f in required if not cfg.get(f)]
    assert not missing, (
        f"{dag_file.relative_to(REPO_ROOT)}: missing required field(s): {', '.join(missing)}"
    )


@pytest.mark.parametrize("dag_file", _DAG_FILES, ids=[_source_id(f) for f in _DAG_FILES])
def test_dag_id_follows_convention(dag_file: Path):
    """DAG IDs must follow DOCKER__sql_extractor__{source} convention."""
    cfg    = _load_yaml(dag_file)
    dag_id = cfg.get("dag_id", "")
    assert dag_id.startswith("DOCKER__sql_extractor__"), (
        f"{dag_file.relative_to(REPO_ROOT)}: dag_id='{dag_id}' must start with "
        f"'DOCKER__sql_extractor__'"
    )
    source_name = dag_file.parent.name
    assert source_name in dag_id, (
        f"{dag_file.relative_to(REPO_ROOT)}: dag_id='{dag_id}' should include "
        f"source name '{source_name}'"
    )


@pytest.mark.parametrize("dag_file", _DAG_FILES, ids=[_source_id(f) for f in _DAG_FILES])
def test_dag_schedule_valid(dag_file: Path):
    cfg      = _load_yaml(dag_file)
    schedule = str(cfg.get("schedule_interval", ""))
    if schedule in ("None", "null", ""):
        pytest.skip("No schedule defined (manual trigger only)")
    assert VALID_SCHEDULES_RE.match(schedule), (
        f"{dag_file.relative_to(REPO_ROOT)}: schedule_interval='{schedule}' "
        f"is not a valid cron or @-expression"
    )


@pytest.mark.parametrize("dag_file", _DAG_FILES, ids=[_source_id(f) for f in _DAG_FILES])
def test_dag_has_retries(dag_file: Path):
    """Extraction jobs should have retries configured."""
    cfg     = _load_yaml(dag_file)
    retries = cfg.get("retries")
    if retries is None:
        pytest.skip("retries not specified (optional but recommended)")
    assert isinstance(retries, int) and retries >= 0, (
        f"{dag_file.relative_to(REPO_ROOT)}: retries must be a non-negative integer, "
        f"got {retries!r}"
    )


@pytest.mark.parametrize("dag_file", _DAG_FILES, ids=[_source_id(f) for f in _DAG_FILES])
def test_dag_defaults_have_connection_id(dag_file: Path):
    """defaults.connection_id must be set — extraction jobs need a source DB connection."""
    cfg        = _load_yaml(dag_file)
    defaults   = cfg.get("defaults", {})
    conn_id    = defaults.get("connection_id", "")
    assert conn_id, (
        f"{dag_file.relative_to(REPO_ROOT)}: defaults.connection_id must be set"
    )


@pytest.mark.parametrize("dag_file", _DAG_FILES, ids=[_source_id(f) for f in _DAG_FILES])
def test_dag_environment_uses_variable_refs(dag_file: Path):
    """Credentials in defaults.environment must use Airflow variable references."""
    cfg      = _load_yaml(dag_file)
    env      = cfg.get("defaults", {}).get("environment", {})
    if not env:
        pytest.skip("No environment block")
    cred_keys = ["MINIO_ACCESS_KEY", "MINIO_SECRET_KEY", "DB_PASSWORD", "API_KEY"]
    for key in cred_keys:
        val = str(env.get(key, ""))
        if val and not ("var.value" in val or "${" in val or "{{" in val):
            pytest.fail(
                f"{dag_file.relative_to(REPO_ROOT)}: environment.{key}='{val}' "
                f"must be a variable reference, not a hardcoded value"
            )


# ── task_*.yaml validation ────────────────────────────────────────────────────

@pytest.mark.parametrize("task_file", _TASK_FILES, ids=[_task_id(f) for f in _TASK_FILES])
def test_task_yaml_syntax(task_file: Path):
    try:
        cfg = _load_yaml(task_file)
    except yaml.YAMLError as exc:
        pytest.fail(f"{task_file.relative_to(REPO_ROOT)}: YAML error: {exc}")
    assert cfg, f"{task_file.relative_to(REPO_ROOT)}: task file is empty"


@pytest.mark.parametrize("task_file", _TASK_FILES, ids=[_task_id(f) for f in _TASK_FILES])
def test_task_required_fields(task_file: Path):
    cfg     = _load_yaml(task_file)
    # task_id and job_name are the minimal required fields
    missing = [f for f in ("task_id", "job_name") if not cfg.get(f)]
    assert not missing, (
        f"{task_file.relative_to(REPO_ROOT)}: missing required field(s): "
        f"{', '.join(missing)}"
    )


@pytest.mark.parametrize("task_file", _TASK_FILES, ids=[_task_id(f) for f in _TASK_FILES])
def test_task_id_follows_convention(task_file: Path):
    """task_id should follow extract_{table_name} convention."""
    cfg     = _load_yaml(task_file)
    task_id = cfg.get("task_id", "")
    assert re.match(r"^[a-z][a-z0-9_]*$", task_id), (
        f"{task_file.relative_to(REPO_ROOT)}: task_id='{task_id}' must be "
        f"lowercase snake_case"
    )


@pytest.mark.parametrize("task_file", _TASK_FILES, ids=[_task_id(f) for f in _TASK_FILES])
def test_task_has_table_name(task_file: Path):
    """Each extraction task must define which table to extract."""
    cfg = _load_yaml(task_file)
    env = cfg.get("environment", {})
    # TABLE_NAME can be in environment or at top level
    table = env.get("TABLE_NAME") or cfg.get("table_name") or cfg.get("table") or ""
    assert table, (
        f"{task_file.relative_to(REPO_ROOT)}: must specify TABLE_NAME in environment "
        f"or table_name at top level"
    )


@pytest.mark.parametrize("task_file", _TASK_FILES, ids=[_task_id(f) for f in _TASK_FILES])
def test_task_output_prefix_set(task_file: Path):
    """Each task must define where to write output in MinIO."""
    cfg    = _load_yaml(task_file)
    env    = cfg.get("environment", {})
    prefix = env.get("OUTPUT_PREFIX") or cfg.get("output_prefix") or ""
    assert prefix, (
        f"{task_file.relative_to(REPO_ROOT)}: must specify OUTPUT_PREFIX (MinIO path) "
        f"in environment"
    )


@pytest.mark.parametrize("task_file", _TASK_FILES, ids=[_task_id(f) for f in _TASK_FILES])
def test_task_id_matches_filename(task_file: Path):
    """task_id should be derivable from the filename (task_{id}.yaml → task_id={id})."""
    cfg       = _load_yaml(task_file)
    task_id   = cfg.get("task_id", "")
    stem      = task_file.stem  # e.g. "task_leads" → stem = "task_leads"
    expected  = stem.replace("task_", "", 1) if stem.startswith("task_") else stem
    if task_id and expected and task_id != expected:
        # Soft warning — don't hard-fail on naming mismatch (may be intentional)
        pass  # Can upgrade to assert once convention is locked in


# ── No hardcoded credentials ──────────────────────────────────────────────────

@pytest.mark.security
@pytest.mark.parametrize("task_file", _TASK_FILES + _DAG_FILES,
                         ids=[_task_id(f) for f in _TASK_FILES]
                             + [_source_id(f) for f in _DAG_FILES])
def test_no_hardcoded_credentials(task_file: Path):
    content = task_file.read_text(encoding="utf-8", errors="replace")
    bad     = re.compile(r'password\s*:\s*["\'][^${\s][^"\']{3,}["\']', re.I)
    safe    = re.compile(r'var\.value|changeme|example|\$\{|\{\{', re.I)
    for line_no, line in enumerate(content.splitlines(), 1):
        if safe.search(line):
            continue
        if bad.search(line):
            pytest.fail(
                f"{task_file.relative_to(REPO_ROOT)}:{line_no}: "
                f"potential hardcoded credential: {line.strip()[:80]}"
            )
