"""
Config Integrity Tests — Architecture Rules & Security

BLOCKING tests that enforce Gold Standard 2026 rules across all config files:

1. TestCredentialSecurity   — No hardcoded secrets in any config or SQL file
2. TestNamingConventions    — Database, table, and DAG ID naming rules
3. TestDAGIDUniqueness      — All generated DAG IDs are globally unique
4. TestCrossLayerConsistency — Silver → Bronze and Gold → Silver references valid
5. TestVersionConsistency   — All configs declare a version field
6. TestLayerTagging         — Configs carry correct layer tags
"""

import re
import pytest
import yaml
from pathlib import Path

REPO_ROOT = Path(__file__).parent.parent
CONFIG_DIR = REPO_ROOT / "config"
BRONZE_DIR = CONFIG_DIR / "bronze"
SILVER_DIR = CONFIG_DIR / "silver"
GOLD_DIR   = CONFIG_DIR / "gold"
BF_DIR     = REPO_ROOT / "backfill_requests"
SQL_EXT_DIR = REPO_ROOT / "sql-extractor"


# ── Helpers ───────────────────────────────────────────────────────────────────

def _load_yaml(path: Path) -> dict:
    with path.open() as fh:
        return yaml.safe_load(fh) or {}


def _all_config_files():
    """All YAML and SQL files in config/, sql-extractor/, backfill_requests/."""
    files = []
    for pattern in ("**/*.yaml", "**/*.yml", "**/*.sql"):
        for root in (CONFIG_DIR, SQL_EXT_DIR, BF_DIR):
            if root.exists():
                files.extend(root.rglob(pattern.lstrip("**/")))
    return [f for f in files if f.is_file()]


def _all_yaml_files():
    files = []
    for pattern in ("**/*.yaml", "**/*.yml"):
        for root in (CONFIG_DIR, SQL_EXT_DIR, BF_DIR):
            if root.exists():
                files.extend(root.rglob(pattern.lstrip("**/")))
    return [f for f in files if f.is_file()]


def _all_sql_files():
    return list(CONFIG_DIR.rglob("*.sql")) if CONFIG_DIR.exists() else []


def _bronze_tables() -> dict[str, Path]:
    """Returns {database.table_or_view: yaml_path} for all bronze configs."""
    tables = {}
    if not BRONZE_DIR.exists():
        return tables
    for f in BRONZE_DIR.rglob("*.yaml"):
        cfg = _load_yaml(f)
        db  = cfg.get("database", "")
        tbl = cfg.get("table") or cfg.get("view") or ""
        if db and tbl:
            tables[f"{db}.{tbl}"] = f
    return tables


def _silver_tables() -> dict[str, Path]:
    """Returns {target_db.table: config_path} for all silver configs."""
    tables: dict[str, Path] = {}
    if not SILVER_DIR.exists():
        return tables
    for source_dir in SILVER_DIR.iterdir():
        if not source_dir.is_dir() or source_dir.name.startswith("_"):
            continue
        for table_dir in source_dir.iterdir():
            if not table_dir.is_dir() or table_dir.name.startswith("_"):
                continue
            # AUTO mode
            cfg_file = table_dir / "config.yaml"
            if cfg_file.exists():
                cfg = _load_yaml(cfg_file)
                db  = cfg.get("target", {}).get("database", "")
                tbl = cfg.get("target", {}).get("table", table_dir.name)
                if db and tbl:
                    tables[f"{db}.{tbl}"] = cfg_file
            # MANUAL mode
            dag_file = table_dir / "dag.yaml"
            schema_file = table_dir / "schema.yaml"
            if dag_file.exists() and schema_file.exists():
                schema = _load_yaml(schema_file)
                db  = schema.get("database", "")
                tbl = schema.get("table", table_dir.name)
                if db and tbl:
                    tables[f"{db}.{tbl}"] = dag_file
    return tables


# ── Credential Security ───────────────────────────────────────────────────────

# Patterns that indicate a hardcoded secret
_SECRET_PATTERNS = [
    (re.compile(r'password\s*[:=]\s*["\'][^${\s][^"\']{3,}["\']', re.I),
     "hardcoded password"),
    (re.compile(r'api[_-]?key\s*[:=]\s*["\'][A-Za-z0-9/+]{16,}["\']', re.I),
     "hardcoded API key"),
    (re.compile(r'secret[_-]?key\s*[:=]\s*["\'][A-Za-z0-9/+]{16,}["\']', re.I),
     "hardcoded secret key"),
    (re.compile(r'access[_-]?key\s*[:=]\s*["\'][A-Za-z0-9/+]{16,}["\']', re.I),
     "hardcoded access key"),
    (re.compile(r'-----BEGIN (?:RSA |EC )?PRIVATE KEY-----'),
     "private key"),
    (re.compile(r'AKIA[0-9A-Z]{16}'),
     "AWS access key ID"),
    (re.compile(r'ghp_[A-Za-z0-9]{36}'),
     "GitHub personal access token"),
]

# Safe patterns that look like credentials but aren't (variable references, examples)
_SAFE_PATTERNS = [
    re.compile(r'\$\{[A-Z_]+\}'),          # ${ENV_VAR}
    re.compile(r'\{\{[^}]+\}\}'),           # {{ var }}
    re.compile(r'your[-_]'),                # "your-password"
    re.compile(r'<[A-Z_]+>'),              # <PLACEHOLDER>
    re.compile(r'changeme|example|test|dummy|placeholder|xxx', re.I),
]


@pytest.mark.security
class TestCredentialSecurity:
    """No hardcoded credentials anywhere in configs or SQL."""

    def _is_safe_line(self, line: str) -> bool:
        return any(p.search(line) for p in _SAFE_PATTERNS)

    @pytest.mark.parametrize("config_file", _all_config_files(),
                             ids=[str(f.relative_to(REPO_ROOT)) for f in _all_config_files()])
    def test_no_hardcoded_credentials(self, config_file):
        content = config_file.read_text(encoding="utf-8", errors="replace")
        violations = []
        for line_no, line in enumerate(content.splitlines(), 1):
            if self._is_safe_line(line):
                continue
            for pattern, label in _SECRET_PATTERNS:
                if pattern.search(line):
                    violations.append(f"  line {line_no}: {label} — {line.strip()[:80]}")
        assert not violations, (
            f"Potential hardcoded credential(s) in {config_file.relative_to(REPO_ROOT)}:\n"
            + "\n".join(violations)
        )

    def test_no_production_ips_hardcoded(self):
        """IPs must come from environment variables, not be hardcoded in configs."""
        # Glynac production IP prefixes (from CLAUDE.md)
        prod_ip_pattern = re.compile(r'(?:10\.104\.|128\.199\.|146\.190\.)\d+\.\d+')
        violations = []
        for f in _all_config_files():
            content = f.read_text(encoding="utf-8", errors="replace")
            for line_no, line in enumerate(content.splitlines(), 1):
                if self._is_safe_line(line):
                    continue
                if prod_ip_pattern.search(line):
                    violations.append(
                        f"  {f.relative_to(REPO_ROOT)}:{line_no}: {line.strip()[:80]}"
                    )
        assert not violations, (
            "Hardcoded production IPs found (use ${MINIO_ENDPOINT} or similar):\n"
            + "\n".join(violations)
        )


# ── Naming Conventions ────────────────────────────────────────────────────────

@pytest.mark.integrity
class TestNamingConventions:
    """Enforce database/table naming conventions across all layers."""

    _DB_RE  = re.compile(r'^[a-z][a-z0-9_]*$')
    _TBL_RE = re.compile(r'^[a-z][a-z0-9_]*$')

    def _check_name(self, name: str, kind: str, path: Path) -> None:
        pattern = self._DB_RE if kind == "database" else self._TBL_RE
        assert pattern.match(name), (
            f"{path.relative_to(REPO_ROOT)}: {kind} '{name}' must be lowercase "
            f"snake_case (letters, digits, underscores; start with letter)"
        )

    @pytest.mark.parametrize("yaml_file",
                             list(BRONZE_DIR.rglob("*.yaml")) if BRONZE_DIR.exists() else [],
                             ids=[str(f.name) for f in (BRONZE_DIR.rglob("*.yaml") if BRONZE_DIR.exists() else [])])
    def test_bronze_database_naming(self, yaml_file):
        cfg = _load_yaml(yaml_file)
        db = cfg.get("database", "")
        if db:
            self._check_name(db, "database", yaml_file)

    @pytest.mark.parametrize("yaml_file",
                             list(BRONZE_DIR.rglob("*.yaml")) if BRONZE_DIR.exists() else [],
                             ids=[str(f.name) for f in (BRONZE_DIR.rglob("*.yaml") if BRONZE_DIR.exists() else [])])
    def test_bronze_table_naming(self, yaml_file):
        cfg = _load_yaml(yaml_file)
        name = cfg.get("table") or cfg.get("view") or ""
        if name:
            self._check_name(name, "table/view", yaml_file)

    def test_silver_target_db_ends_with_silver(self):
        """All Silver target databases must end with '_silver'."""
        violations = []
        if not SILVER_DIR.exists():
            return
        for source_dir in SILVER_DIR.iterdir():
            if not source_dir.is_dir() or source_dir.name.startswith("_"):
                continue
            for table_dir in source_dir.iterdir():
                if not table_dir.is_dir() or table_dir.name.startswith("_"):
                    continue
                # AUTO mode
                cfg_file = table_dir / "config.yaml"
                if cfg_file.exists():
                    cfg = _load_yaml(cfg_file)
                    db = cfg.get("target", {}).get("database", "")
                    if db and not db.endswith("_silver"):
                        violations.append(
                            f"  {cfg_file.relative_to(REPO_ROOT)}: target.database='{db}'"
                        )
                # MANUAL mode
                schema_file = table_dir / "schema.yaml"
                if schema_file.exists() and not cfg_file.exists():
                    schema = _load_yaml(schema_file)
                    db = schema.get("database", "")
                    if db and not db.endswith("_silver"):
                        violations.append(
                            f"  {schema_file.relative_to(REPO_ROOT)}: database='{db}'"
                        )
        assert not violations, (
            "Silver target databases must end with '_silver':\n" + "\n".join(violations)
        )

    def test_gold_database_is_gold(self):
        """All Gold configs must target the 'gold' database."""
        violations = []
        if not GOLD_DIR.exists():
            return
        for f in GOLD_DIR.rglob("schema.yaml"):
            cfg = _load_yaml(f)
            db = cfg.get("database", "")
            if db and db != "gold":
                violations.append(f"  {f.relative_to(REPO_ROOT)}: database='{db}'")
        assert not violations, (
            "Gold schema.yaml must have database='gold':\n" + "\n".join(violations)
        )


# ── DAG ID Uniqueness ─────────────────────────────────────────────────────────

@pytest.mark.integrity
class TestDAGIDUniqueness:
    """Generated DAG IDs must be globally unique across all layers."""

    def _collect_dag_ids(self) -> dict[str, list[Path]]:
        dag_ids: dict[str, list[Path]] = {}

        # Bronze: dag_id = bronze_{database} (one DAG per source in taskgroup mode)
        # or derived from config path. Collect from dag.yaml if present.
        for layer_dir in (BRONZE_DIR, SILVER_DIR, GOLD_DIR):
            if not layer_dir.exists():
                continue
            for dag_file in layer_dir.rglob("dag.yaml"):
                cfg = _load_yaml(dag_file)
                dag_id = cfg.get("dag_id") or cfg.get("name") or ""
                if dag_id:
                    dag_ids.setdefault(dag_id, []).append(dag_file)

        # sql-extractor dag.yaml files
        if SQL_EXT_DIR.exists():
            for dag_file in SQL_EXT_DIR.rglob("dag.yaml"):
                cfg = _load_yaml(dag_file)
                dag_id = cfg.get("dag_id") or ""
                if dag_id:
                    dag_ids.setdefault(dag_id, []).append(dag_file)

        return dag_ids

    def test_dag_ids_globally_unique(self):
        dag_ids = self._collect_dag_ids()
        duplicates = {k: v for k, v in dag_ids.items() if len(v) > 1}
        if duplicates:
            msg_lines = []
            for dag_id, paths in duplicates.items():
                msg_lines.append(f"  dag_id='{dag_id}':")
                for p in paths:
                    msg_lines.append(f"    - {p.relative_to(REPO_ROOT)}")
            pytest.fail("Duplicate DAG IDs found:\n" + "\n".join(msg_lines))


# ── Cross-Layer Consistency ───────────────────────────────────────────────────

@pytest.mark.integrity
class TestCrossLayerConsistency:
    """Silver source tables must exist in Bronze. Gold sources must exist in Silver/Bronze."""

    def test_silver_auto_source_tables_exist_in_bronze(self):
        """Every Silver AUTO config's source.database.source.table must have a Bronze config."""
        if not SILVER_DIR.exists():
            return

        bronze = _bronze_tables()
        violations = []

        for source_dir in SILVER_DIR.iterdir():
            if not source_dir.is_dir() or source_dir.name.startswith("_"):
                continue
            for table_dir in source_dir.iterdir():
                if not table_dir.is_dir() or table_dir.name.startswith("_"):
                    continue
                cfg_file = table_dir / "config.yaml"
                if not cfg_file.exists():
                    continue
                cfg = _load_yaml(cfg_file)
                src_db  = cfg.get("source", {}).get("database", "")
                src_tbl = cfg.get("source", {}).get("table", "")
                if not src_db or not src_tbl:
                    continue
                key = f"{src_db}.{src_tbl}"
                if key not in bronze:
                    violations.append(
                        f"  {cfg_file.relative_to(REPO_ROOT)}: "
                        f"source '{key}' not found in Bronze configs"
                    )

        assert not violations, (
            "Silver configs reference Bronze tables that don't exist:\n"
            + "\n".join(violations)
        )

    def test_silver_source_databases_match_folder_name(self):
        """Silver source database should match the parent folder name (source naming convention).

        Known aliases: Some sources use a different ClickHouse database name than their folder name.
        e.g., ERPNext data lives in the 'nexterp' ClickHouse database but the folder is 'erpnext'.
        """
        if not SILVER_DIR.exists():
            return
        # Folder → acceptable source database aliases
        _FOLDER_DB_ALIASES: dict[str, set[str]] = {
            "erpnext": {"nexterp", "erpnext"},
        }
        violations = []
        for source_dir in SILVER_DIR.iterdir():
            if not source_dir.is_dir() or source_dir.name.startswith("_"):
                continue
            for table_dir in source_dir.iterdir():
                if not table_dir.is_dir() or table_dir.name.startswith("_"):
                    continue
                cfg_file = table_dir / "config.yaml"
                if not cfg_file.exists():
                    continue
                cfg    = _load_yaml(cfg_file)
                src_db = cfg.get("source", {}).get("database", "")
                if not src_db:
                    continue
                allowed = _FOLDER_DB_ALIASES.get(source_dir.name, {source_dir.name})
                if src_db not in allowed:
                    violations.append(
                        f"  {cfg_file.relative_to(REPO_ROOT)}: "
                        f"source.database='{src_db}' but folder is '{source_dir.name}'"
                    )
        assert not violations, (
            "Silver source.database doesn't match parent folder name:\n"
            + "\n".join(violations)
        )

    def test_no_silver_silver_source_references(self):
        """Silver configs must not reference other Silver tables as source (use Bronze)."""
        if not SILVER_DIR.exists():
            return
        violations = []
        for source_dir in SILVER_DIR.iterdir():
            if not source_dir.is_dir() or source_dir.name.startswith("_"):
                continue
            for table_dir in source_dir.iterdir():
                cfg_file = table_dir / "config.yaml"
                if not cfg_file.exists():
                    continue
                cfg    = _load_yaml(cfg_file)
                src_db = cfg.get("source", {}).get("database", "")
                if src_db.endswith("_silver"):
                    violations.append(
                        f"  {cfg_file.relative_to(REPO_ROOT)}: "
                        f"source.database='{src_db}' (Silver→Silver not allowed)"
                    )
        assert not violations, (
            "Silver configs must reference Bronze (not Silver) as source:\n"
            + "\n".join(violations)
        )


# ── Version Consistency ───────────────────────────────────────────────────────

@pytest.mark.integrity
class TestVersionConsistency:
    """Every YAML config must declare a 'version' field."""

    # Files that legitimately omit version (templates, snippets, etc.)
    _VERSION_EXEMPT = {"_transforms.yaml", "_defaults.yaml", "_templates"}

    def _is_exempt(self, path: Path) -> bool:
        return any(part in self._VERSION_EXEMPT for part in path.parts)

    @pytest.mark.parametrize("yaml_file", _all_yaml_files(),
                             ids=[str(f.relative_to(REPO_ROOT)) for f in _all_yaml_files()])
    def test_config_has_version_field(self, yaml_file):
        if self._is_exempt(yaml_file):
            pytest.skip("Exempt file")
        cfg = _load_yaml(yaml_file)
        # Not all YAML files are layer configs (e.g., tests.yaml, dag.yaml sub-files)
        # Only enforce on files that look like configs (have 'database' or 'layer' or 'dag_id')
        is_config = any(k in cfg for k in ("database", "layer", "dag_id", "source", "target"))
        if not is_config:
            pytest.skip("Not a layer config file")
        assert "version" in cfg, (
            f"{yaml_file.relative_to(REPO_ROOT)}: missing 'version' field"
        )


# ── Layer Tag Validation ──────────────────────────────────────────────────────

@pytest.mark.integrity
class TestLayerTagging:
    """Config tags must include the correct layer name."""

    VALID_LAYERS = {"bronze", "silver", "gold", "timeline", "stream", "sql-extractor"}

    def _check_layer_tag(self, cfg: dict, expected_layer: str, path: Path) -> None:
        tags = cfg.get("tags", [])
        if not tags:
            return  # tags are optional
        assert any(t in self.VALID_LAYERS for t in tags), (
            f"{path.relative_to(REPO_ROOT)}: tags {tags!r} must include a valid layer "
            f"({', '.join(sorted(self.VALID_LAYERS))})"
        )
        # If layer is explicitly set, check it matches
        if expected_layer:
            assert expected_layer in tags or cfg.get("layer") == expected_layer, (
                f"{path.relative_to(REPO_ROOT)}: expected layer tag '{expected_layer}' "
                f"but got tags {tags!r}"
            )

    def test_bronze_layer_tags(self):
        if not BRONZE_DIR.exists():
            return
        for f in BRONZE_DIR.rglob("*.yaml"):
            cfg = _load_yaml(f)
            if "tags" in cfg:
                self._check_layer_tag(cfg, "bronze", f)

    def test_silver_layer_tags(self):
        if not SILVER_DIR.exists():
            return
        for source_dir in SILVER_DIR.iterdir():
            if not source_dir.is_dir() or source_dir.name.startswith("_"):
                continue
            for table_dir in source_dir.iterdir():
                for yaml_file in table_dir.glob("*.yaml"):
                    cfg = _load_yaml(yaml_file)
                    if "tags" in cfg:
                        self._check_layer_tag(cfg, "silver", yaml_file)

    def test_gold_layer_tags(self):
        if not GOLD_DIR.exists():
            return
        for f in GOLD_DIR.rglob("*.yaml"):
            cfg = _load_yaml(f)
            if "tags" in cfg:
                self._check_layer_tag(cfg, "gold", f)
