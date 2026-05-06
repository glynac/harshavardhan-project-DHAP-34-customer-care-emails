#!/usr/bin/env bash
# deploy.sh — Trigger staging or prod deployment workflows
#
# Usage:
#   ./scripts/deploy.sh staging                        # sync configs + docker jobs
#   ./scripts/deploy.sh staging --configs-only         # sync configs only
#   ./scripts/deploy.sh staging --docker-only          # docker jobs only
#   ./scripts/deploy.sh staging --sha abc1234          # pin to specific SHA
#   ./scripts/deploy.sh prod --sha abc1234             # prod (SHA required)
#
# Prerequisites:
#   gh CLI authenticated with Glynac-AI org access:
#     gh auth login  (or gh auth switch if already added)

set -euo pipefail

REPO="Glynac-AI/airflow-dag-configs"

# ── Colours ───────────────────────────────────────────────────
RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'
CYAN='\033[0;36m'; BOLD='\033[1m'; NC='\033[0m'

info()    { echo -e "${CYAN}${BOLD}[deploy]${NC} $*"; }
success() { echo -e "${GREEN}✓${NC} $*"; }
warn()    { echo -e "${YELLOW}⚠${NC}  $*"; }
die()     { echo -e "${RED}✗ ERROR:${NC} $*" >&2; exit 1; }

# ── Parse arguments ───────────────────────────────────────────
ENV="${1:-}"
CONFIGS=true
DOCKER=true
SHA=""

[ -z "$ENV" ] && { echo "Usage: $0 <staging|prod> [--configs-only|--docker-only] [--sha <commit>]"; exit 1; }
[[ "$ENV" != "staging" && "$ENV" != "prod" ]] && die "Environment must be 'staging' or 'prod', got '$ENV'"

shift
while [[ $# -gt 0 ]]; do
  case "$1" in
    --configs-only) DOCKER=false ;;
    --docker-only)  CONFIGS=false ;;
    --sha)          SHA="${2:-}"; shift ;;
    *) die "Unknown argument: $1" ;;
  esac
  shift
done

# Prod requires a SHA
if [[ "$ENV" == "prod" && -z "$SHA" ]]; then
  die "prod deploys require --sha <commit_sha> (must be a SHA already deployed to staging)"
fi

# ── Auth check ────────────────────────────────────────────────
info "Checking gh authentication..."
if ! gh auth status --hostname github.com &>/dev/null; then
  die "Not authenticated. Run: gh auth login"
fi

CURRENT_USER=$(gh api user --jq '.login' 2>/dev/null || echo "unknown")
info "Authenticated as: ${BOLD}${CURRENT_USER}${NC}"

# Quick repo access check
if ! gh repo view "$REPO" &>/dev/null; then
  die "Cannot access $REPO. Check your gh account has Glynac-AI org access.\n  Switch account: gh auth switch\n  Add account:    gh auth login"
fi

# ── Prompt for pipeline key (never echoed) ────────────────────
echo ""
echo -e "${BOLD}Pipeline key${NC} (from 1Password — input hidden):"
read -rs PIPELINE_KEY
echo ""
[ -z "$PIPELINE_KEY" ] && die "Pipeline key cannot be empty"

# ── Confirm ───────────────────────────────────────────────────
echo ""
echo -e "${BOLD}Deploy summary:${NC}"
echo -e "  Environment : ${CYAN}${ENV}${NC}"
echo -e "  Configs     : $([ "$CONFIGS" = true ] && echo "${GREEN}yes${NC}" || echo "skip")"
echo -e "  Docker jobs : $([ "$DOCKER" = true ] && echo "${GREEN}yes${NC}" || echo "skip")"
if [ -n "$SHA" ]; then
  echo -e "  SHA         : ${YELLOW}${SHA}${NC}"
else
  echo -e "  SHA         : HEAD of main"
fi
echo ""
read -rp "Proceed? [y/N] " CONFIRM
[[ "$CONFIRM" =~ ^[Yy]$ ]] || { echo "Aborted."; exit 0; }

# ── Helper: trigger workflow and watch ────────────────────────
trigger_workflow() {
  local workflow="$1"
  local label="$2"

  info "Triggering ${label}..."

  local args=(
    --repo "$REPO"
    --field "environment=${ENV}"
    --field "pipeline_key=${PIPELINE_KEY}"
  )
  [ -n "$SHA" ] && args+=(--field "commit_sha=${SHA}")

  if ! gh workflow run "$workflow" "${args[@]}"; then
    die "Failed to trigger ${label}"
  fi

  # Brief pause so the run appears in the API
  sleep 3

  # Get the run ID of the most recently triggered run for this workflow
  RUN_ID=$(gh run list \
    --repo "$REPO" \
    --workflow "$workflow" \
    --limit 1 \
    --json databaseId \
    --jq '.[0].databaseId' 2>/dev/null || echo "")

  if [ -n "$RUN_ID" ]; then
    success "Run started: ${BOLD}${RUN_ID}${NC}"
    echo -e "  Watch: ${CYAN}https://github.com/${REPO}/actions/runs/${RUN_ID}${NC}"
    echo ""

    read -rp "  Watch live in terminal? [y/N] " WATCH
    if [[ "$WATCH" =~ ^[Yy]$ ]]; then
      gh run watch "$RUN_ID" --repo "$REPO" || true
      # Print final status
      CONCLUSION=$(gh run view "$RUN_ID" --repo "$REPO" --json conclusion --jq '.conclusion' 2>/dev/null || echo "unknown")
      if [[ "$CONCLUSION" == "success" ]]; then
        success "${label} completed successfully"
      else
        warn "${label} finished with status: ${CONCLUSION}"
      fi
    fi
  else
    warn "Could not retrieve run ID — check GitHub Actions manually"
  fi
}

# ── Trigger workflows ─────────────────────────────────────────
echo ""

if [ "$CONFIGS" = true ]; then
  trigger_workflow "sync-to-minio.yml" "Sync Configs to MinIO (${ENV})"
fi

if [ "$DOCKER" = true ]; then
  trigger_workflow "build-docker-jobs.yml" "Build Docker Jobs (${ENV})"
fi

echo ""
success "All workflows triggered for ${BOLD}${ENV}${NC}"
echo -e "  All runs: ${CYAN}https://github.com/${REPO}/actions${NC}"
