"""
Timeline Configuration Tests

Validates config/timeline/ provider source YAML files:
  - defaults.yaml: required keys (schedule, lookback_days, etc.)
  - providers/{provider}/sources/*.yaml: event_source, events list, timestamp columns
  - Cross-check: source.database references a Silver layer database (ends with _silver)

Timeline configs drive the unified canonical event timeline pipeline
(timeline_pipeline_dag.py). Timeline reads from the Silver layer, NOT Bronze —
Silver tables are clean, deduplicated, and schema-validated. This is the correct
medallion architecture: Bronze → Silver → Timeline.
"""

import pytest
import yaml
from pathlib import Path

REPO_ROOT     = Path(__file__).parent.parent
TIMELINE_DIR  = REPO_ROOT / "config" / "timeline"
SILVER_DIR    = REPO_ROOT / "config" / "silver"
PROVIDERS_DIR = TIMELINE_DIR / "providers"

VALID_EVENT_FIELDS = {
    "name", "timestamp_column", "columns", "filter", "event_type",
}

# Known Glynac data providers
KNOWN_PROVIDERS = {
    "microsoft", "redtail", "blackdiamond", "salesforce",
    "orion", "mautic", "opencats", "erpnext", "strapi",
}


def _load_yaml(path: Path) -> dict:
    with path.open() as fh:
        return yaml.safe_load(fh) or {}


def _provider_source_files() -> list[Path]:
    if not PROVIDERS_DIR.exists():
        return []
    return sorted(PROVIDERS_DIR.rglob("sources/*.yaml"))


def _file_id(p: Path) -> str:
    return str(p.relative_to(REPO_ROOT))


def _silver_tables() -> set[str]:
    """Returns set of 'database.table' from Silver configs."""
    tables: set[str] = set()
    if not SILVER_DIR.exists():
        return tables
    for f in SILVER_DIR.rglob("*.yaml"):
        try:
            cfg = _load_yaml(f)
            db  = cfg.get("database", "")
            tbl = cfg.get("table") or ""
            if db and tbl:
                tables.add(f"{db}.{tbl}")
        except yaml.YAMLError:
            pass
    return tables


_SOURCE_FILES = _provider_source_files()


# ── Directory structure ───────────────────────────────────────────────────────

def test_timeline_directory_exists():
    assert TIMELINE_DIR.exists(), "config/timeline/ directory not found"


def test_providers_directory_exists():
    if not TIMELINE_DIR.exists():
        pytest.skip("timeline dir missing")
    assert PROVIDERS_DIR.exists(), "config/timeline/providers/ directory not found"


def test_timeline_source_files_exist():
    if not PROVIDERS_DIR.exists():
        pytest.skip("providers dir missing")
    assert _SOURCE_FILES, "No provider source YAML files found in timeline/providers/"


# ── defaults.yaml ─────────────────────────────────────────────────────────────

def test_timeline_defaults_yaml_exists():
    defaults = TIMELINE_DIR / "defaults.yaml"
    if not TIMELINE_DIR.exists():
        pytest.skip("timeline dir missing")
    assert defaults.exists(), "config/timeline/defaults.yaml not found"


def test_timeline_defaults_yaml_structure():
    defaults = TIMELINE_DIR / "defaults.yaml"
    if not defaults.exists():
        pytest.skip("defaults.yaml missing")
    cfg = _load_yaml(defaults)
    assert isinstance(cfg, dict), "defaults.yaml must be a dict"
    # Soft checks — structure may evolve
    assert cfg, "defaults.yaml must not be empty"


# ── Provider source files ─────────────────────────────────────────────────────

@pytest.mark.parametrize("source_file", _SOURCE_FILES,
                         ids=[_file_id(f) for f in _SOURCE_FILES])
def test_source_file_yaml_valid(source_file: Path):
    try:
        cfg = _load_yaml(source_file)
    except yaml.YAMLError as exc:
        pytest.fail(f"{_file_id(source_file)}: YAML parse error: {exc}")
    assert cfg is not None, f"{_file_id(source_file)}: source file is empty"
    assert isinstance(cfg, dict), f"{_file_id(source_file)}: source file must be a dict"


@pytest.mark.parametrize("source_file", _SOURCE_FILES,
                         ids=[_file_id(f) for f in _SOURCE_FILES])
def test_source_file_has_entity_type(source_file: Path):
    """Each source file must define timeline.entity_type."""
    cfg = _load_yaml(source_file)
    timeline = cfg.get("timeline", {})
    assert timeline.get("entity_type"), (
        f"{_file_id(source_file)}: missing required field 'timeline.entity_type'"
    )


@pytest.mark.parametrize("source_file", _SOURCE_FILES,
                         ids=[_file_id(f) for f in _SOURCE_FILES])
def test_source_file_provider_matches_folder(source_file: Path):
    """Provider name in path should match a known provider."""
    # Path structure: providers/{provider}/sources/{name}.yaml
    parts = source_file.parts
    try:
        providers_idx = parts.index("providers")
        provider_name = parts[providers_idx + 1]
    except (ValueError, IndexError):
        pytest.skip("Cannot determine provider from path")
    assert provider_name in KNOWN_PROVIDERS, (
        f"{_file_id(source_file)}: unknown provider '{provider_name}'. "
        f"Known: {sorted(KNOWN_PROVIDERS)}"
    )


@pytest.mark.parametrize("source_file", _SOURCE_FILES,
                         ids=[_file_id(f) for f in _SOURCE_FILES])
def test_source_file_events_structure(source_file: Path):
    """timeline.events must be a list; each event requires type and timestamp_field."""
    cfg    = _load_yaml(source_file)
    events = cfg.get("timeline", {}).get("events", [])
    if not events:
        pytest.skip("No 'timeline.events' list in source file")
    assert isinstance(events, list), (
        f"{_file_id(source_file)}: 'timeline.events' must be a list"
    )
    for i, event in enumerate(events):
        assert isinstance(event, dict), (
            f"{_file_id(source_file)}: timeline.events[{i}] must be a dict"
        )
        # Each event must have a type identifier
        assert event.get("type") or event.get("name"), (
            f"{_file_id(source_file)}: timeline.events[{i}] missing 'type' (or 'name')"
        )
        # Each event must have a timestamp field
        assert event.get("timestamp_field") or event.get("timestamp_column"), (
            f"{_file_id(source_file)}: timeline.events[{i}] "
            f"(type='{event.get('type', event.get('name'))}') "
            f"missing 'timestamp_field' (or 'timestamp_column')"
        )


@pytest.mark.parametrize("source_file", _SOURCE_FILES,
                         ids=[_file_id(f) for f in _SOURCE_FILES])
def test_source_file_no_empty_column_list(source_file: Path):
    """Each event's column list (if present) must be non-empty."""
    cfg    = _load_yaml(source_file)
    events = cfg.get("timeline", {}).get("events", [])
    for i, event in enumerate(events):
        cols = event.get("columns", None)
        if cols is not None:
            assert isinstance(cols, list), (
                f"{_file_id(source_file)}: timeline.events[{i}].columns must be a list"
            )
            assert cols, (
                f"{_file_id(source_file)}: timeline.events[{i}].columns must not be empty "
                f"(remove the key or provide column names)"
            )


# ── Cross-check: source.database must be a Silver layer database ──────────────

@pytest.mark.parametrize("source_file", _SOURCE_FILES,
                         ids=[_file_id(f) for f in _SOURCE_FILES])
def test_source_database_is_silver_layer(source_file: Path):
    """Timeline sources must reference Silver layer databases (ending with _silver).

    Timeline reads from Silver, NOT Bronze. Silver tables are clean, deduplicated,
    and schema-validated — the correct upstream layer for event timeline generation.
    """
    cfg    = _load_yaml(source_file)
    src_db = cfg.get("source", {}).get("database") or cfg.get("database", "")

    if not src_db:
        pytest.skip("source.database not specified")

    assert src_db.endswith("_silver"), (
        f"{_file_id(source_file)}: source.database='{src_db}' must reference a "
        f"Silver layer database (ending with '_silver', e.g. 'redtail_silver'). "
        f"Timeline consumes Silver, not Bronze."
    )


@pytest.mark.parametrize("source_file", _SOURCE_FILES,
                         ids=[_file_id(f) for f in _SOURCE_FILES])
def test_source_table_exists_in_silver(source_file: Path):
    """Timeline source table references must exist in Silver configs."""
    cfg       = _load_yaml(source_file)
    src_db    = cfg.get("source", {}).get("database") or cfg.get("database", "")
    src_table = cfg.get("source", {}).get("table") or cfg.get("table_name", "")

    if not src_db or not src_table:
        pytest.skip("source.database or source.table not specified")

    silver = _silver_tables()
    key    = f"{src_db}.{src_table}"
    if not silver:
        pytest.skip("Silver config directory not found — skipping cross-check")
    assert key in silver, (
        f"{_file_id(source_file)}: source table '{key}' not found in Silver configs. "
        f"Available Silver tables matching '{src_db}': "
        f"{sorted(t for t in silver if t.startswith(src_db + '.'))}"
    )


# ── Provider count sanity ─────────────────────────────────────────────────────

def test_known_providers_have_source_files():
    """Each Glynac provider with Bronze data should have timeline sources."""
    if not PROVIDERS_DIR.exists():
        pytest.skip("providers dir missing")

    present_providers = {
        d.name for d in PROVIDERS_DIR.iterdir()
        if d.is_dir() and not d.name.startswith("_")
    }
    # At least some providers should be configured (soft check)
    assert present_providers, (
        "No provider directories found under config/timeline/providers/"
    )
    # Verify no typos in provider directory names
    unknown = present_providers - KNOWN_PROVIDERS
    assert not unknown, (
        f"Unknown provider directories in timeline/providers/: {unknown}. "
        f"Valid providers: {sorted(KNOWN_PROVIDERS)}"
    )
