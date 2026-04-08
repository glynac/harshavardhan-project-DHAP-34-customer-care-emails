"""
Backfill Request Validation Tests

Every file in backfill_requests/*.yaml must:
  1. Be valid YAML
  2. Have required fields: version, backfill_id, metadata, dag, date_range, execution
  3. Have a valid date range (start <= end, ISO 8601 format)
  4. Reference a known layer (bronze/silver/gold)
  5. Have a unique backfill_id
  6. Have valid execution mode (sequential/parallel)
  7. Not be empty
"""

import re
import pytest
import yaml
from datetime import date
from pathlib import Path

REPO_ROOT  = Path(__file__).parent.parent
BF_DIR     = REPO_ROOT / "backfill_requests"

# Valid layer values in backfill requests
VALID_LAYERS = {"bronze", "silver", "gold"}

# Valid execution modes
VALID_MODES = {"sequential", "parallel"}

# Valid priority values
VALID_PRIORITIES = {"critical", "high", "normal", "low"}

# ISO 8601 date pattern
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _load_yaml(path: Path) -> dict:
    with path.open() as fh:
        return yaml.safe_load(fh) or {}


def _backfill_files() -> list[Path]:
    if not BF_DIR.exists():
        return []
    return sorted(BF_DIR.glob("*.yaml"))


def _bf_id(path: Path) -> str:
    return path.name


_BF_FILES = _backfill_files()


# ── Basic syntax & existence ──────────────────────────────────────────────────

@pytest.mark.backfill
class TestBackfillBasics:

    def test_backfill_directory_exists(self):
        assert BF_DIR.exists(), "backfill_requests/ directory not found"

    def test_backfill_files_exist(self):
        assert _BF_FILES, "No backfill request YAML files found in backfill_requests/"

    @pytest.mark.parametrize("bf_file", _BF_FILES, ids=[_bf_id(f) for f in _BF_FILES])
    def test_yaml_syntax_valid(self, bf_file):
        try:
            data = _load_yaml(bf_file)
        except yaml.YAMLError as exc:
            pytest.fail(f"{bf_file.name}: YAML parse error: {exc}")
        assert data, f"{bf_file.name}: backfill file is empty"
        assert isinstance(data, dict), f"{bf_file.name}: backfill file must be a dict"


# ── Required fields ───────────────────────────────────────────────────────────

@pytest.mark.backfill
@pytest.mark.parametrize("bf_file", _BF_FILES, ids=[_bf_id(f) for f in _BF_FILES])
def test_required_top_level_fields(bf_file):
    data = _load_yaml(bf_file)
    required = ["version", "backfill_id", "metadata", "dag", "date_range", "execution"]
    missing = [f for f in required if f not in data]
    assert not missing, f"{bf_file.name}: missing required field(s): {', '.join(missing)}"


@pytest.mark.backfill
@pytest.mark.parametrize("bf_file", _BF_FILES, ids=[_bf_id(f) for f in _BF_FILES])
def test_backfill_id_non_empty(bf_file):
    data = _load_yaml(bf_file)
    bf_id = data.get("backfill_id", "")
    assert bf_id, f"{bf_file.name}: backfill_id must be a non-empty string"
    assert isinstance(bf_id, str), f"{bf_file.name}: backfill_id must be a string"


@pytest.mark.backfill
@pytest.mark.parametrize("bf_file", _BF_FILES, ids=[_bf_id(f) for f in _BF_FILES])
def test_metadata_fields(bf_file):
    data    = _load_yaml(bf_file)
    meta    = data.get("metadata", {})
    assert isinstance(meta, dict), f"{bf_file.name}: metadata must be a dict"
    required_meta = ["requested_by", "reason"]
    missing = [f for f in required_meta if not meta.get(f)]
    assert not missing, (
        f"{bf_file.name}: metadata missing required field(s): {', '.join(missing)}"
    )


@pytest.mark.backfill
@pytest.mark.parametrize("bf_file", _BF_FILES, ids=[_bf_id(f) for f in _BF_FILES])
def test_dag_fields(bf_file):
    data     = _load_yaml(bf_file)
    dag_cfg  = data.get("dag", {})
    assert isinstance(dag_cfg, dict), f"{bf_file.name}: dag must be a dict"
    assert dag_cfg.get("dag_id"), f"{bf_file.name}: dag.dag_id must be non-empty"


@pytest.mark.backfill
@pytest.mark.parametrize("bf_file", _BF_FILES, ids=[_bf_id(f) for f in _BF_FILES])
def test_dag_layer_valid(bf_file):
    data    = _load_yaml(bf_file)
    layer   = data.get("dag", {}).get("layer", "")
    if not layer:
        pytest.skip("dag.layer not specified (optional)")
    assert layer in VALID_LAYERS, (
        f"{bf_file.name}: dag.layer='{layer}' invalid. Valid: {sorted(VALID_LAYERS)}"
    )


# ── Date range validation ─────────────────────────────────────────────────────

@pytest.mark.backfill
@pytest.mark.parametrize("bf_file", _BF_FILES, ids=[_bf_id(f) for f in _BF_FILES])
def test_date_range_format(bf_file):
    data        = _load_yaml(bf_file)
    date_range  = data.get("date_range", {})
    start_raw   = str(date_range.get("start", ""))
    end_raw     = str(date_range.get("end", ""))

    assert start_raw, f"{bf_file.name}: date_range.start is required"
    assert end_raw, f"{bf_file.name}: date_range.end is required"
    assert _DATE_RE.match(start_raw), (
        f"{bf_file.name}: date_range.start='{start_raw}' must be ISO 8601 (YYYY-MM-DD)"
    )
    assert _DATE_RE.match(end_raw), (
        f"{bf_file.name}: date_range.end='{end_raw}' must be ISO 8601 (YYYY-MM-DD)"
    )


@pytest.mark.backfill
@pytest.mark.parametrize("bf_file", _BF_FILES, ids=[_bf_id(f) for f in _BF_FILES])
def test_date_range_start_lte_end(bf_file):
    data        = _load_yaml(bf_file)
    date_range  = data.get("date_range", {})
    start_raw   = str(date_range.get("start", ""))
    end_raw     = str(date_range.get("end", ""))

    if not (_DATE_RE.match(start_raw) and _DATE_RE.match(end_raw)):
        pytest.skip("Date format invalid (covered by test_date_range_format)")

    start_dt = date.fromisoformat(start_raw)
    end_dt   = date.fromisoformat(end_raw)
    assert start_dt <= end_dt, (
        f"{bf_file.name}: date_range.start ({start_raw}) must be <= end ({end_raw})"
    )


@pytest.mark.backfill
@pytest.mark.parametrize("bf_file", _BF_FILES, ids=[_bf_id(f) for f in _BF_FILES])
def test_date_range_not_too_wide(bf_file):
    """Warn if date range exceeds 2 years — likely a mistake."""
    data        = _load_yaml(bf_file)
    date_range  = data.get("date_range", {})
    start_raw   = str(date_range.get("start", ""))
    end_raw     = str(date_range.get("end", ""))

    if not (_DATE_RE.match(start_raw) and _DATE_RE.match(end_raw)):
        pytest.skip("Date format invalid")

    start_dt = date.fromisoformat(start_raw)
    end_dt   = date.fromisoformat(end_raw)
    days     = (end_dt - start_dt).days
    assert days <= 730, (
        f"{bf_file.name}: date range spans {days} days (> 730 / 2 years). "
        f"If intentional, verify resource impact."
    )


# ── Execution config ──────────────────────────────────────────────────────────

@pytest.mark.backfill
@pytest.mark.parametrize("bf_file", _BF_FILES, ids=[_bf_id(f) for f in _BF_FILES])
def test_execution_mode_valid(bf_file):
    data      = _load_yaml(bf_file)
    exec_cfg  = data.get("execution", {})
    mode      = exec_cfg.get("mode", "")
    if not mode:
        pytest.skip("execution.mode not specified (optional)")
    assert mode in VALID_MODES, (
        f"{bf_file.name}: execution.mode='{mode}' invalid. Valid: {sorted(VALID_MODES)}"
    )


@pytest.mark.backfill
@pytest.mark.parametrize("bf_file", _BF_FILES, ids=[_bf_id(f) for f in _BF_FILES])
def test_clear_existing_is_boolean(bf_file):
    data      = _load_yaml(bf_file)
    exec_cfg  = data.get("execution", {})
    clear     = exec_cfg.get("clear_existing")
    if clear is None:
        pytest.skip("clear_existing not specified (optional)")
    assert isinstance(clear, bool), (
        f"{bf_file.name}: execution.clear_existing must be a boolean, got {type(clear).__name__}"
    )


@pytest.mark.backfill
@pytest.mark.parametrize("bf_file", _BF_FILES, ids=[_bf_id(f) for f in _BF_FILES])
def test_metadata_priority_valid(bf_file):
    data     = _load_yaml(bf_file)
    priority = data.get("metadata", {}).get("priority")
    if not priority:
        pytest.skip("metadata.priority not specified (optional)")
    assert priority in VALID_PRIORITIES, (
        f"{bf_file.name}: metadata.priority='{priority}' invalid. "
        f"Valid: {sorted(VALID_PRIORITIES)}"
    )


# ── Uniqueness ────────────────────────────────────────────────────────────────

@pytest.mark.backfill
def test_backfill_ids_unique():
    """All backfill_id values must be globally unique."""
    ids: dict[str, Path] = {}
    duplicates = []
    for bf_file in _BF_FILES:
        data  = _load_yaml(bf_file)
        bf_id = data.get("backfill_id", "")
        if not bf_id:
            continue
        if bf_id in ids:
            duplicates.append(
                f"  '{bf_id}': {ids[bf_id].name} and {bf_file.name}"
            )
        ids[bf_id] = bf_file
    assert not duplicates, "Duplicate backfill_id(s):\n" + "\n".join(duplicates)


# ── No credentials ────────────────────────────────────────────────────────────

@pytest.mark.backfill
@pytest.mark.security
@pytest.mark.parametrize("bf_file", _BF_FILES, ids=[_bf_id(f) for f in _BF_FILES])
def test_no_credentials_in_backfill_request(bf_file):
    """Backfill files must not contain hardcoded credentials."""
    content = bf_file.read_text(encoding="utf-8", errors="replace")
    # A basic check: passwords/tokens that look real (not placeholders)
    import re
    bad_patterns = [
        re.compile(r'password\s*:\s*["\'][^${\s][^"\']{3,}["\']', re.I),
        re.compile(r'token\s*:\s*["\'][A-Za-z0-9+/]{20,}["\']', re.I),
    ]
    safe_patterns = [
        re.compile(r'\$\{[A-Z_]+\}'),
        re.compile(r'\{\{[^}]+\}\}'),
        re.compile(r'changeme|example|test|dummy', re.I),
    ]
    violations = []
    for line_no, line in enumerate(content.splitlines(), 1):
        if any(p.search(line) for p in safe_patterns):
            continue
        for bp in bad_patterns:
            if bp.search(line):
                violations.append(f"  line {line_no}: {line.strip()[:80]}")
    assert not violations, (
        f"{bf_file.name}: potential hardcoded credential(s):\n" + "\n".join(violations)
    )
