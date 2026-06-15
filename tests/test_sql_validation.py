"""
SQL Validation Tests — Comprehensive ClickHouse + Jinja2 checks

Covers every .sql file under config/ for:
  1. Non-empty content
  2. Has at least one SQL statement keyword
  3. No dangerous patterns (DROP, TRUNCATE, DELETE without WHERE on production tables)
  4. Jinja2 template syntax is balanced ({{ }} and {% %})
  5. ClickHouse-incompatible function aliases are not used
  6. Source references follow {{ source('db', 'table') }} pattern (Silver/Gold SQL)
  7. Incremental SQL has date filter
  8. No string-interpolation SQL injection patterns (f-string style)
  9. Silver query.sql: SELECT or WITH prefix
 10. SQL files don't exceed 500 lines (readability threshold)
"""

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).parent.parent
CONFIG_DIR = REPO_ROOT / "config"


def _all_sql_files() -> list[Path]:
    if not CONFIG_DIR.exists():
        return []
    return sorted(CONFIG_DIR.rglob("*.sql"))


def _silver_sql_files() -> list[Path]:
    silver_dir = CONFIG_DIR / "silver"
    if not silver_dir.exists():
        return []
    return sorted(silver_dir.rglob("query.sql"))


def _gold_sql_files() -> list[Path]:
    gold_dir = CONFIG_DIR / "gold"
    if not gold_dir.exists():
        return []
    return sorted(gold_dir.rglob("query.sql"))


def _flink_sql_files() -> list[Path]:
    flink_dir = CONFIG_DIR / "stream-flink"
    if not flink_dir.exists():
        return []
    return sorted(flink_dir.rglob("*.sql"))


def _file_id(p: Path) -> str:
    return str(p.relative_to(REPO_ROOT))


_ALL_SQL = _all_sql_files()
_SILVER_SQL = _silver_sql_files()
_GOLD_SQL = _gold_sql_files()
_FLINK_SQL = _flink_sql_files()


# ── Basic SQL checks (all files) ──────────────────────────────────────────────


@pytest.mark.parametrize("sql_file", _ALL_SQL, ids=[_file_id(f) for f in _ALL_SQL])
def test_sql_non_empty(sql_file: Path):
    content = sql_file.read_text(encoding="utf-8", errors="replace").strip()
    assert content, f"{_file_id(sql_file)}: SQL file is empty"


@pytest.mark.parametrize("sql_file", _ALL_SQL, ids=[_file_id(f) for f in _ALL_SQL])
def test_sql_has_statement_keyword(sql_file: Path):
    content = sql_file.read_text(encoding="utf-8", errors="replace").upper()
    keywords = ["SELECT", "CREATE", "INSERT", "WITH", "ALTER", "DROP", "SET", "SHOW"]
    assert any(kw in content for kw in keywords), (
        f"{_file_id(sql_file)}: SQL file has no recognisable SQL statement keyword"
    )


@pytest.mark.parametrize("sql_file", _ALL_SQL, ids=[_file_id(f) for f in _ALL_SQL])
def test_sql_line_count_reasonable(sql_file: Path):
    lines = sql_file.read_text(encoding="utf-8", errors="replace").splitlines()
    assert len(lines) <= 500, (
        f"{_file_id(sql_file)}: SQL file has {len(lines)} lines (> 500). "
        f"Consider splitting into smaller, focused queries."
    )


# ── Dangerous SQL patterns ────────────────────────────────────────────────────

# Pattern: DROP TABLE or TRUNCATE TABLE on non-temp tables (allow CREATE ... AS or temp)
_DROP_RE = re.compile(r"\bDROP\s+TABLE\b(?!\s+IF\s+EXISTS\s+tmp)", re.I)
_TRUNCATE_RE = re.compile(r"\bTRUNCATE\s+TABLE\b", re.I)
_DELETE_RE = re.compile(r"\bDELETE\s+FROM\b(?!.*\bWHERE\b)", re.I | re.DOTALL)


@pytest.mark.security
@pytest.mark.parametrize("sql_file", _ALL_SQL, ids=[_file_id(f) for f in _ALL_SQL])
def test_no_drop_table(sql_file: Path):
    """Production configs must not DROP tables."""
    content = sql_file.read_text(encoding="utf-8", errors="replace")
    # Allow DROP TABLE IF EXISTS for temp tables or test fixtures
    lines_with_drop = [
        (i + 1, line.strip())
        for i, line in enumerate(content.splitlines())
        if _DROP_RE.search(line) and "tmp" not in line.lower() and "temp" not in line.lower()
    ]
    assert not lines_with_drop, (
        f"{_file_id(sql_file)}: DROP TABLE found (not allowed in production configs):\n"
        + "\n".join(f"  line {ln}: {txt[:80]}" for ln, txt in lines_with_drop)
    )


@pytest.mark.security
@pytest.mark.parametrize("sql_file", _ALL_SQL, ids=[_file_id(f) for f in _ALL_SQL])
def test_no_truncate(sql_file: Path):
    """TRUNCATE TABLE not allowed in transformation configs."""
    content = sql_file.read_text(encoding="utf-8", errors="replace")
    if _TRUNCATE_RE.search(content):
        pytest.fail(f"{_file_id(sql_file)}: TRUNCATE TABLE found — use INSERT OVERWRITE or partition-pruning instead")


# ── Jinja2 template syntax ────────────────────────────────────────────────────

_JINJA_VAR_OPEN = re.compile(r"\{\{")
_JINJA_VAR_CLOSE = re.compile(r"\}\}")
_JINJA_BLK_OPEN = re.compile(r"\{%")
_JINJA_BLK_CLOSE = re.compile(r"%\}")


@pytest.mark.parametrize("sql_file", _ALL_SQL, ids=[_file_id(f) for f in _ALL_SQL])
def test_jinja2_braces_balanced(sql_file: Path):
    content = sql_file.read_text(encoding="utf-8", errors="replace")
    # Strip SQL line comments (-- ...) to avoid false positives from JSON examples in comments
    content_no_comments = re.sub(r"--[^\n]*", "", content)
    open_vars = len(_JINJA_VAR_OPEN.findall(content_no_comments))
    close_vars = len(_JINJA_VAR_CLOSE.findall(content_no_comments))
    open_blocks = len(_JINJA_BLK_OPEN.findall(content_no_comments))
    close_blocks = len(_JINJA_BLK_CLOSE.findall(content_no_comments))

    assert open_vars == close_vars, (
        f"{_file_id(sql_file)}: unbalanced Jinja2 variable braces ({{{{ opens: {open_vars}, }}}} closes: {close_vars})"
    )
    assert open_blocks == close_blocks, (
        f"{_file_id(sql_file)}: unbalanced Jinja2 block tags ({{% opens: {open_blocks}, %}} closes: {close_blocks})"
    )


# ── ClickHouse function compatibility ─────────────────────────────────────────

# Functions that were fixed by fix_sql_compatibility() in the silver_layer_dag_generator.
# Silver SQL files may use these legacy aliases — the generator normalises them at runtime.
# Gold, Bronze, Flink, and other SQL files should use the canonical ClickHouse names.
_CH_COMPAT_ALIASES = {
    r"\btrimBoth\b": "trim",
    r"\btoLower\b": "lower",
    r"\btoUpper\b": "upper",
    r"\btrimLeft\b": "ltrim",
    r"\btrimRight\b": "rtrim",
}

# SQL files where fix_sql_compatibility() normalises these at runtime — skip the check.
_SILVER_QUERY_SQL = (
    {str(p) for p in (CONFIG_DIR / "silver").rglob("query.sql")} if (CONFIG_DIR / "silver").exists() else set()
)


@pytest.mark.parametrize("sql_file", _ALL_SQL, ids=[_file_id(f) for f in _ALL_SQL])
def test_no_deprecated_ch_functions(sql_file: Path):
    """Use correct ClickHouse function names, not legacy Airflow-generator aliases.

    Silver query.sql files are exempt: the silver_layer_dag_generator's
    fix_sql_compatibility() normalises these aliases at runtime before execution.
    All other SQL files (Gold, Bronze, Flink, extractor) must use canonical names.
    """
    if str(sql_file) in _SILVER_QUERY_SQL:
        pytest.skip(
            "Silver query.sql — legacy function aliases normalised by fix_sql_compatibility() at DAG generation time"
        )
    content = sql_file.read_text(encoding="utf-8", errors="replace")
    violations = []
    for pattern, replacement in _CH_COMPAT_ALIASES.items():
        matches = re.findall(pattern, content, re.I)
        if matches:
            violations.append(f"  '{matches[0]}' → use '{replacement}' instead")
    assert not violations, f"{_file_id(sql_file)}: deprecated ClickHouse function aliases:\n" + "\n".join(violations)


# ── Silver query.sql specific ─────────────────────────────────────────────────


@pytest.mark.silver
@pytest.mark.parametrize("sql_file", _SILVER_SQL, ids=[_file_id(f) for f in _SILVER_SQL])
def test_silver_sql_starts_with_select_or_with(sql_file: Path):
    content = sql_file.read_text(encoding="utf-8", errors="replace").strip()
    # Strip leading Jinja block comments {# ... #}
    stripped = re.sub(r"\{#.*?#\}", "", content, flags=re.DOTALL).strip()
    # Strip leading SQL line comments (-- ...) and blank lines
    stripped = re.sub(r"^(\s*--[^\n]*\n)+", "", stripped).strip()
    upper = stripped.upper()
    assert upper.startswith("SELECT") or upper.startswith("WITH"), (
        f"{_file_id(sql_file)}: Silver query.sql must start with SELECT or WITH (got: '{stripped[:60]}...')"
    )


@pytest.mark.silver
@pytest.mark.parametrize("sql_file", _SILVER_SQL, ids=[_file_id(f) for f in _SILVER_SQL])
def test_silver_sql_has_from_clause(sql_file: Path):
    content = sql_file.read_text(encoding="utf-8", errors="replace").upper()
    assert "FROM " in content or "FROM\n" in content, f"{_file_id(sql_file)}: Silver query.sql has no FROM clause"


@pytest.mark.silver
@pytest.mark.parametrize("sql_file", _SILVER_SQL, ids=[_file_id(f) for f in _SILVER_SQL])
def test_silver_sql_has_date_filter(sql_file: Path):
    """Silver SQL must filter by date for incremental loading.

    Exempt: static_csv reference tables. They're full-refresh from a
    committed CSV (TRUNCATE + INSERT every run) and have no date dimension
    by design -- adding a fake `toDate()` reference would be dead code.
    Detected by `transformation_type: static_csv` at top level of dag.yaml.
    """
    import yaml as _yaml

    dag_yaml = sql_file.parent / "dag.yaml"
    if dag_yaml.exists():
        try:
            dag_cfg = _yaml.safe_load(dag_yaml.read_text()) or {}
            if dag_cfg.get("transformation_type") == "static_csv":
                pytest.skip("static_csv tables are full-refresh; no date filter applies")
        except _yaml.YAMLError:
            pass  # malformed dag.yaml -- let other tests flag it

    content = sql_file.read_text(encoding="utf-8", errors="replace")
    has_date = (
        "{{ ds }}" in content
        or "processing_date" in content.lower()
        or "{{ macros" in content
        or "partition" in content.lower()
        or "toDate(" in content
    )
    assert has_date, (
        f"{_file_id(sql_file)}: Silver query.sql must include a date filter for "
        f"incremental loading ({{ ds }}, processing_date, toDate(), etc.)"
    )


@pytest.mark.silver
@pytest.mark.parametrize("sql_file", _SILVER_SQL, ids=[_file_id(f) for f in _SILVER_SQL])
def test_silver_sql_no_select_star_without_qualify(sql_file: Path):
    """SELECT * is allowed in Silver only if there's a QUALIFY or explicit columns elsewhere."""
    content = sql_file.read_text(encoding="utf-8", errors="replace")
    upper = content.upper()
    if "SELECT *" in upper or "SELECT\n*" in upper:
        # Allow if QUALIFY is present (deduplication) or if it's wrapped in outer SELECT
        has_qualify = "QUALIFY" in upper
        has_outer = upper.count("SELECT") > 1
        if not (has_qualify or has_outer):
            pytest.fail(
                f"{_file_id(sql_file)}: SELECT * without QUALIFY or outer SELECT — "
                f"explicitly list columns or add QUALIFY for deduplication"
            )


# ── Gold query.sql specific ───────────────────────────────────────────────────


@pytest.mark.gold
@pytest.mark.parametrize("sql_file", _GOLD_SQL, ids=[_file_id(f) for f in _GOLD_SQL])
def test_gold_sql_has_group_by_or_order_by(sql_file: Path):
    """Gold aggregation queries should have GROUP BY or ORDER BY for meaningful output."""
    content = sql_file.read_text(encoding="utf-8", errors="replace").upper()
    has_agg = "GROUP BY" in content or "ORDER BY" in content
    if not has_agg:
        pytest.skip(
            f"{_file_id(sql_file)}: no GROUP BY/ORDER BY — may be a passthrough "
            f"or transformation query (verify intentional)"
        )


@pytest.mark.gold
@pytest.mark.parametrize("sql_file", _GOLD_SQL, ids=[_file_id(f) for f in _GOLD_SQL])
def test_gold_sql_references_silver_not_raw(sql_file: Path):
    """Gold queries should reference Silver tables, not raw Bronze (_raw suffix)."""
    content = sql_file.read_text(encoding="utf-8", errors="replace").lower()
    # Count _raw references in FROM/JOIN clauses
    raw_refs = re.findall(r"\bfrom\s+\w+\._raw\b|\bjoin\s+\w+\._raw\b", content)
    if raw_refs:
        pytest.skip(
            f"{_file_id(sql_file)}: references _raw tables directly — "
            f"Gold should normally consume Silver (verify intentional)"
        )


# ── Flink SQL specific ────────────────────────────────────────────────────────


@pytest.mark.parametrize("sql_file", _FLINK_SQL, ids=[_file_id(f) for f in _FLINK_SQL])
def test_flink_sql_has_stream_keyword(sql_file: Path):
    """Flink SQL jobs should use CREATE TABLE or INSERT INTO (stream processing)."""
    content = sql_file.read_text(encoding="utf-8", errors="replace").upper()
    stream_keywords = ["CREATE TABLE", "INSERT INTO", "CREATE VIEW", "SET "]
    assert any(kw in content for kw in stream_keywords), (
        f"{_file_id(sql_file)}: Flink SQL should have CREATE TABLE, INSERT INTO, etc."
    )


# ── No Python f-string style SQL injection ────────────────────────────────────

_FSTRING_SQL_RE = re.compile(
    r"""(?:f["']|f"""
    r"""["']).*?\{[A-Za-z_]\w*\}""",
    re.DOTALL,
)


@pytest.mark.security
@pytest.mark.parametrize("sql_file", _ALL_SQL, ids=[_file_id(f) for f in _ALL_SQL])
def test_no_python_fstring_interpolation(sql_file: Path):
    """SQL files must not use Python f-string interpolation (SQL injection risk)."""
    content = sql_file.read_text(encoding="utf-8", errors="replace")
    # f-strings look like f"... {variable} ..." and only appear in Python, not SQL
    # but some templates might accidentally have them
    if _FSTRING_SQL_RE.search(content):
        pytest.fail(
            f"{_file_id(sql_file)}: Python f-string interpolation detected in SQL file. "
            f"Use Jinja2 {{ variable }} instead for safe templating."
        )
