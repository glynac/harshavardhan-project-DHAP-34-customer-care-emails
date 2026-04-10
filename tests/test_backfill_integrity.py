"""
Backfill Integrity Tests — Cross-File Consistency & Architecture Rules

Gold Standard 2026 | airflow-dag-configs

These tests enforce cross-file integrity across ALL backfill_requests/*.yaml.
They run BEFORE execution and catch systemic problems that single-file schema
validation cannot detect.

Test classes:
  1. TestBackfillIDUniqueness    — All backfill_id values are globally unique
  2. TestBackfillIDFormat        — All IDs follow BF-YYYY-NNN naming convention
  3. TestDAGIDNamingConventions  — dag_id follows {layer}_{source}_{table} convention
  4. TestLayerDAGIDAlignment     — dag_id prefix matches dag.layer declaration
  5. TestVersionConsistency      — All files declare consistent schema version
  6. TestNoOverlappingRequests   — No two requests for same dag_id with overlapping dates
  7. TestDAGIDConfigCoverage     — dag_id (if silver/gold) references a known config directory
  8. TestClearExistingSafety     — clear_existing: true requests require reason ≥ 30 chars

Markers: @pytest.mark.integrity
"""

import re
from datetime import date
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).parent.parent
BF_DIR = REPO_ROOT / "backfill_requests"
CONFIG_DIR = REPO_ROOT / "config"

# ── Helpers ───────────────────────────────────────────────────────────────────

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _load_yaml(path: Path) -> dict:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8", errors="replace")) or {}
    except yaml.YAMLError:
        return {}


def _all_backfill_files() -> list[Path]:
    if not BF_DIR.exists():
        return []
    return sorted(BF_DIR.glob("*.yaml"))


def _all_backfill_data() -> list[tuple[Path, dict]]:
    """Returns [(path, data), ...] for all parseable backfill files."""
    return [(f, _load_yaml(f)) for f in _all_backfill_files()]


def _date_or_none(raw: str) -> date | None:
    """Parse ISO 8601 date string, return None if invalid."""
    raw = str(raw).strip()
    if _DATE_RE.match(raw):
        try:
            return date.fromisoformat(raw)
        except ValueError:
            return None
    return None


def _known_config_dag_ids() -> set[str]:
    """
    Derive dag_id values from config/ directory structure.

    Convention: config/{layer}/{source}/{table}/ → {layer}_{source}_{table}
    Any directory 3 levels deep under config/ with a dag.yaml is a known DAG.
    Also check for config.yaml (auto-mode) as alternative marker.

    Directory names may contain hyphens (e.g. mautic-metrics/) but dag_ids must
    use only lowercase letters, digits, and underscores per Airflow convention.
    Hyphens in directory names are normalized to underscores in the derived dag_id.
    """
    dag_ids: set[str] = set()
    if not CONFIG_DIR.exists():
        return dag_ids

    for layer_dir in CONFIG_DIR.iterdir():
        if not layer_dir.is_dir() or layer_dir.name.startswith(("_", ".")):
            continue
        layer = layer_dir.name  # bronze, silver, gold, timeline

        for source_dir in layer_dir.iterdir():
            if not source_dir.is_dir() or source_dir.name.startswith(("_", ".")):
                continue
            source = source_dir.name

            for table_dir in source_dir.iterdir():
                if not table_dir.is_dir() or table_dir.name.startswith(("_", ".")):
                    continue
                table = table_dir.name
                # Check both MANUAL (dag.yaml) and AUTO (config.yaml) modes
                if (table_dir / "dag.yaml").exists() or (table_dir / "config.yaml").exists():
                    # Normalize hyphens → underscores to match Airflow dag_id convention
                    dag_id = f"{layer}_{source}_{table}".replace("-", "_")
                    dag_ids.add(dag_id)

    return dag_ids


_BF_FILES = _all_backfill_files()
_BF_DATA = _all_backfill_data()
_KNOWN_CONFIG_DAG_IDS = _known_config_dag_ids()


def _bf_id(path: Path) -> str:
    return path.name


# =============================================================================
# 1. Backfill ID Uniqueness
# =============================================================================

@pytest.mark.integrity
class TestBackfillIDUniqueness:
    """All backfill_id values across ALL files in backfill_requests/ must be unique."""

    def test_backfill_directory_has_files(self):
        assert BF_DIR.exists(), "backfill_requests/ directory does not exist"
        assert _BF_FILES, "No backfill YAML files found in backfill_requests/"

    def test_all_backfill_ids_unique(self):
        """Duplicate backfill_id causes audit trail collisions and webhook confusion."""
        seen: dict[str, Path] = {}
        duplicates: list[str] = []

        for bf_file, data in _BF_DATA:
            bf_id = str(data.get("backfill_id", "")).strip()
            if not bf_id:
                continue  # Covered by schema validation
            if bf_id in seen:
                duplicates.append(
                    f"  '{bf_id}': appears in both "
                    f"{seen[bf_id].name} and {bf_file.name}"
                )
            else:
                seen[bf_id] = bf_file

        assert not duplicates, (
            "Duplicate backfill_id(s) detected — each request must have a unique ID:\n"
            + "\n".join(duplicates)
        )


# =============================================================================
# 2. Backfill ID Format
# =============================================================================

# Production format: BF-YYYY-NNN  (e.g. BF-2026-001)
# Test/CI format:    BF-TEST-NNN or BF-TEST-LABEL-NNN  (e.g. BF-TEST-001, BF-TEST-START-001)
_BF_ID_RE = re.compile(r"^BF[-_](\d{4}|TEST[-_\w]*)[-_]\d+$", re.I)
_BF_ID_RECOMMENDED_RE = re.compile(r"^BF-\d{4}-\d{3,}$")


@pytest.mark.integrity
@pytest.mark.parametrize("bf_file", _BF_FILES, ids=[_bf_id(f) for f in _BF_FILES])
def test_backfill_id_format(bf_file: Path):
    """
    backfill_id must follow BF-YYYY-NNN (production) or BF-TEST-*-NNN (CI test) format.
    BF-YYYY-NNN is the canonical production format (e.g. BF-2026-001).
    BF-TEST-NNN and BF-TEST-LABEL-NNN are valid for CI test fixtures (e.g. BF-TEST-001, BF-TEST-START-001).
    Variants with underscores or different separators are tolerated but warned via xfail.
    """
    data = _load_yaml(bf_file)
    bf_id = str(data.get("backfill_id", "")).strip()
    if not bf_id:
        pytest.skip("backfill_id missing (covered by schema validation)")

    assert _BF_ID_RE.match(bf_id), (
        f"{bf_file.name}: backfill_id='{bf_id}' must follow BF-YYYY-NNN format "
        f"(e.g. BF-2026-001). Got an unrecognized format."
    )

    if not _BF_ID_RECOMMENDED_RE.match(bf_id):
        pytest.xfail(
            f"{bf_file.name}: backfill_id='{bf_id}' is valid but "
            f"the recommended canonical form is BF-YYYY-NNN (e.g. BF-2026-001)"
        )


# =============================================================================
# 3. DAG ID Naming Conventions
# =============================================================================

@pytest.mark.integrity
@pytest.mark.parametrize("bf_file", _BF_FILES, ids=[_bf_id(f) for f in _BF_FILES])
def test_dag_id_naming_convention(bf_file: Path):
    """
    dag_id should follow {layer}_{source}_{table} convention derived from
    the config/ directory structure. Single-segment IDs like 'bronze_mautic'
    are valid top-level DAGs (all-table entry point for a source).
    Rejects dag_id values with spaces, uppercase, or special characters.
    """
    data = _load_yaml(bf_file)
    dag_id = str((data.get("dag") or {}).get("dag_id", "")).strip()
    if not dag_id:
        pytest.skip("dag.dag_id missing (covered by schema validation)")

    # Basic character set: lowercase, digits, underscores
    assert re.match(r"^[a-z][a-z0-9_]*$", dag_id), (
        f"{bf_file.name}: dag_id='{dag_id}' must use only lowercase letters, "
        f"digits, and underscores (no spaces, hyphens, or uppercase letters). "
        f"Convention: {{layer}}_{{source}}_{{table}} e.g. silver_microsoft_email"
    )

    # Must not start or end with underscore
    assert not dag_id.startswith("_") and not dag_id.endswith("_"), (
        f"{bf_file.name}: dag_id='{dag_id}' must not start or end with underscore"
    )


# =============================================================================
# 4. Layer ↔ dag_id Alignment
# =============================================================================

_LAYER_PREFIX_MAP = {
    "bronze": "bronze_",
    "silver": "silver_",
    "gold": "gold_",
    "timeline": "timeline_",
}


@pytest.mark.integrity
@pytest.mark.parametrize("bf_file", _BF_FILES, ids=[_bf_id(f) for f in _BF_FILES])
def test_layer_dag_id_alignment(bf_file: Path):
    """
    If dag.layer is declared, dag_id prefix must match that layer.
    Prevents mismatches like layer: silver + dag_id: bronze_mautic.
    """
    data = _load_yaml(bf_file)
    dag_cfg = data.get("dag") or {}
    dag_id = str(dag_cfg.get("dag_id", "")).strip()
    layer = str(dag_cfg.get("layer", "")).strip().lower()

    if not dag_id or not layer:
        pytest.skip("dag.dag_id or dag.layer not specified")

    if layer not in _LAYER_PREFIX_MAP:
        pytest.skip(f"dag.layer='{layer}' is not a known layer (covered by schema validation)")

    expected_prefix = _LAYER_PREFIX_MAP[layer]
    assert dag_id.startswith(expected_prefix), (
        f"{bf_file.name}: dag_id='{dag_id}' does not match declared layer='{layer}'. "
        f"dag_id must start with '{expected_prefix}' (e.g. '{expected_prefix}microsoft_email'). "
        f"Fix either dag.layer or dag.dag_id."
    )


# =============================================================================
# 5. Schema Version Consistency
# =============================================================================

@pytest.mark.integrity
def test_all_files_same_schema_version():
    """
    All backfill request files should declare the same schema version.
    Mixed versions indicate stale files that may not support new fields.
    """
    versions: dict[str, list[str]] = {}
    for bf_file, data in _BF_DATA:
        version = str(data.get("version", "")).strip()
        if not version:
            continue
        versions.setdefault(version, []).append(bf_file.name)

    if len(versions) <= 1:
        return  # All same (or none declared) — pass

    # Multiple versions found — report
    version_report = "\n".join(
        f"  v{v}: {', '.join(files)}" for v, files in sorted(versions.items())
    )
    pytest.fail(
        f"Multiple schema versions detected across backfill_requests/:\n{version_report}\n"
        f"Update older files to the latest schema version. "
        f"Run: yq eval '.version = \"1.0\"' -i backfill_requests/<file>.yaml"
    )


# =============================================================================
# 6. No Overlapping Date Ranges for Same DAG
# =============================================================================

@pytest.mark.integrity
def test_no_overlapping_date_ranges_same_dag():
    """
    Two backfill requests targeting the same dag_id with overlapping date ranges
    may cause duplicate DAG runs and data corruption. This is a WARNING (xfail)
    not a hard failure, since there are legitimate use cases (different target_tables).
    """
    # Build: {dag_id: [(start, end, filename, target_table), ...]}
    dag_ranges: dict[str, list[tuple[date, date, str, str]]] = {}

    for bf_file, data in _BF_DATA:
        dag_cfg = data.get("dag") or {}
        dag_id = str(dag_cfg.get("dag_id", "")).strip()
        target_table = str(dag_cfg.get("target_table", "") or "").strip()

        date_range = data.get("date_range") or {}
        start_raw = str(date_range.get("start", "")).strip()
        end_raw = str(date_range.get("end", "")).strip()

        start_dt = _date_or_none(start_raw)
        end_dt = _date_or_none(end_raw)

        if not dag_id or not start_dt or not end_dt:
            continue

        dag_ranges.setdefault(dag_id, []).append(
            (start_dt, end_dt, bf_file.name, target_table)
        )

    overlaps: list[str] = []
    for dag_id, ranges in dag_ranges.items():
        if len(ranges) < 2:
            continue
        for i, (s1, e1, f1, t1) in enumerate(ranges):
            for s2, e2, f2, t2 in ranges[i + 1 :]:
                # Skip if they target different tables (no actual overlap)
                if t1 and t2 and t1 != t2:
                    continue
                # Check date overlap: two ranges overlap if s1<=e2 AND s2<=e1
                if s1 <= e2 and s2 <= e1:
                    overlaps.append(
                        f"  dag_id='{dag_id}': {f1} ({s1}→{e1}"
                        + (f", table={t1}" if t1 else "")
                        + f") overlaps {f2} ({s2}→{e2}"
                        + (f", table={t2}" if t2 else "")
                        + ")"
                    )

    if overlaps:
        pytest.xfail(
            "Overlapping date ranges detected for the same dag_id. "
            "This may cause duplicate DAG runs — verify intentional:\n"
            + "\n".join(overlaps)
        )


# =============================================================================
# 7. DAG ID Config Coverage (silver/gold must reference a known config dir)
# =============================================================================

@pytest.mark.integrity
@pytest.mark.parametrize("bf_file", _BF_FILES, ids=[_bf_id(f) for f in _BF_FILES])
def test_dag_id_config_coverage(bf_file: Path):
    """
    For silver and gold layer DAGs, the dag_id must resolve to a known
    config directory (config/{layer}/{source}/{table}/). This catches typos
    and references to DAGs that haven't been configured yet.

    Bronze and top-level DAGs (e.g. bronze_mautic) are exempt — they represent
    entire sources, not individual config-directory tables.

    If config/ directory is empty or DAG is an all-source entry point, skip.
    """
    if not _KNOWN_CONFIG_DAG_IDS:
        pytest.skip("config/ directory is empty or has no dag.yaml files — cannot cross-reference")

    data = _load_yaml(bf_file)
    dag_cfg = data.get("dag") or {}
    dag_id = str(dag_cfg.get("dag_id", "")).strip()
    layer = str(dag_cfg.get("layer", "")).strip().lower()

    if not dag_id or layer not in ("silver", "gold"):
        pytest.skip(f"layer='{layer}' is not silver/gold — skipping config coverage check")

    # Count underscore segments: silver_microsoft_email = 3 segments → full table path
    segments = dag_id.split("_")
    if len(segments) < 3:
        pytest.skip(
            f"dag_id='{dag_id}' appears to be a source-level DAG ({len(segments)} segments) — "
            f"no per-table config directory expected"
        )

    assert dag_id in _KNOWN_CONFIG_DAG_IDS, (
        f"{bf_file.name}: dag_id='{dag_id}' (layer={layer}) does not match any config "
        f"directory in config/{layer}/. "
        f"Expected config/{layer.replace(dag_id.split('_')[0] + '_', '', 1).replace('_', '/', 1)}/ to exist. "
        f"Known {layer} DAGs: {sorted(d for d in _KNOWN_CONFIG_DAG_IDS if d.startswith(layer + '_'))[:10]}"
    )


# =============================================================================
# 8. clear_existing Safety Gate
# =============================================================================

@pytest.mark.integrity
@pytest.mark.parametrize("bf_file", _BF_FILES, ids=[_bf_id(f) for f in _BF_FILES])
def test_clear_existing_requires_detailed_reason(bf_file: Path):
    """
    Backfill requests with clear_existing: true are DESTRUCTIVE — they delete
    and re-trigger existing Airflow DAG runs. These require a detailed reason
    (≥30 characters) to ensure the operator understands the consequences.
    """
    data = _load_yaml(bf_file)
    exec_cfg = data.get("execution") or {}
    clear_existing = exec_cfg.get("clear_existing")

    if not clear_existing:
        return  # Not destructive — no extra requirement

    meta = data.get("metadata") or {}
    reason = str(meta.get("reason", "")).strip()

    assert len(reason) >= 30, (
        f"{bf_file.name}: execution.clear_existing=true is a destructive operation "
        f"(deletes existing DAG runs before re-triggering). "
        f"metadata.reason must be ≥30 characters explaining WHY this is necessary. "
        f"Current reason ({len(reason)} chars): '{reason[:60]}'"
    )


# =============================================================================
# 9. No TEST files in clear_existing=true
# =============================================================================

@pytest.mark.integrity
@pytest.mark.parametrize("bf_file", _BF_FILES, ids=[_bf_id(f) for f in _BF_FILES])
def test_test_files_never_clear_existing(bf_file: Path):
    """
    Files with 'TEST' in their backfill_id must never use clear_existing: true.
    Test backfills should be non-destructive by definition.
    """
    data = _load_yaml(bf_file)
    bf_id = str(data.get("backfill_id", "")).strip().upper()

    if "TEST" not in bf_id:
        return  # Not a test file

    exec_cfg = data.get("execution") or {}
    clear_existing = exec_cfg.get("clear_existing", False)

    assert not clear_existing, (
        f"{bf_file.name}: Test backfill '{bf_id}' must not use "
        f"execution.clear_existing: true. Test runs must be non-destructive. "
        f"Set clear_existing: false to safely skip existing runs."
    )


# =============================================================================
# 10. Webhook URL Uniqueness (no shared URLs across different dag_ids)
# =============================================================================

@pytest.mark.integrity
def test_webhook_urls_consistent():
    """
    All backfill files with webhooks should use the same backend URL domain
    (not necessarily the exact same URL, but the same host). Mixed domains
    suggest misconfiguration — some files pointing to dev, others to prod.
    """
    domains: dict[str, list[str]] = {}
    for bf_file, data in _BF_DATA:
        webhook = data.get("webhook") or {}
        url = str(webhook.get("url", "")).strip()
        if not url or "your-backend.com" in url or "localhost" in url:
            continue  # Placeholder or local — skip

        import re as _re
        match = _re.match(r"https?://([^/]+)", url)
        if match:
            domain = match.group(1)
            domains.setdefault(domain, []).append(bf_file.name)

    if len(domains) > 1:
        domain_report = "\n".join(
            f"  {d}: {', '.join(files)}" for d, files in sorted(domains.items())
        )
        pytest.xfail(
            f"Multiple webhook domains detected across backfill files. "
            f"Ensure all files point to the same backend environment:\n{domain_report}"
        )
