#!/usr/bin/env bash
[ -n "${BASH_VERSION:-}" ] || exec /usr/bin/env bash "$0" "$@"
set -euo pipefail

# Runs Python tests, Orca install/soul consistency, and shell syntax checks for apps/dispatcher/team.
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TEAM_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
DISPATCHER_DIR="$(cd "$TEAM_DIR/.." && pwd)"

CI_MODE=false
if [ "${1:-}" = "--ci" ]; then
  CI_MODE=true
fi

export PYTHONDONTWRITEBYTECODE=1
# Clear git hook env vars (e.g. GIT_INDEX_FILE) so temp-repo git calls in tests stay isolated.
unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_OBJECT_DIRECTORY \
  GIT_ALTERNATE_OBJECT_DIRECTORIES GIT_COMMON_DIR GIT_CONFIG_PARAMETERS \
  GIT_CONFIG_COUNT GIT_PREFIX || true

PYTEST_FILES=()
while IFS= read -r file; do
  PYTEST_FILES+=("$file")
done < <(find "$TEAM_DIR/bin" "$TEAM_DIR/orca" -maxdepth 1 -name 'test_*.py' | sort)

if [ ${#PYTEST_FILES[@]} -eq 0 ]; then
  echo "No Python test files found under $TEAM_DIR" >&2
  exit 1
fi

cd "$DISPATCHER_DIR"

RUFF_ARGS=(check --isolated --select E,F --ignore E501 --target-version py39 "$TEAM_DIR/bin" "$TEAM_DIR/orca")
if command -v ruff >/dev/null 2>&1; then
  ruff "${RUFF_ARGS[@]}"
elif command -v uv >/dev/null 2>&1; then
  uv run --with ruff ruff "${RUFF_ARGS[@]}"
elif python3 -m ruff --version >/dev/null 2>&1; then
  python3 -m ruff "${RUFF_ARGS[@]}"
else
  echo "ruff is required to lint dispatcher team Python files" >&2
  exit 1
fi

if command -v uv >/dev/null 2>&1; then
  uv run --with pytest pytest -q -o cache_dir=/tmp/vdt-team-pytest-cache "${PYTEST_FILES[@]}"
else
  python3 -m pytest -q -o cache_dir=/tmp/vdt-team-pytest-cache "${PYTEST_FILES[@]}"
fi

if [ "$CI_MODE" = true ]; then
  python3 "$TEAM_DIR/orca/install-orca.py" --check-souls
else
  python3 "$TEAM_DIR/orca/install-orca.py" --check
fi

bash -n "$TEAM_DIR/bin/check-team.sh"
if command -v zsh >/dev/null 2>&1; then
  for sh_file in "$TEAM_DIR"/bin/*.sh "$TEAM_DIR"/orca/bin/*.sh; do
    [ "$sh_file" = "$TEAM_DIR/bin/check-team.sh" ] && continue
    zsh -n "$sh_file"
  done
fi
