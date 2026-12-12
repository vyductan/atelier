#!/usr/bin/env bash
set -euo pipefail

DESKTOP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$DESKTOP_DIR"

OPEN_AFTER=true
SKIP_TESTS=false
for arg in "$@"; do
  case "$arg" in
    --no-open)
      OPEN_AFTER=false
      ;;
    --skip-tests)
      SKIP_TESTS=true
      ;;
    *)
      echo "Unknown argument: $arg" >&2
      exit 1
      ;;
  esac
done

SIGN_IDENTITY="${ATELIER_SIGN_IDENTITY:-Apple Development: vdt5snet@gmail.com (5J88B4R26S)}"
APP_ID="dev.vyductan.atelier"
DEST="/Applications/Atelier.app"
BUNDLE="$DESKTOP_DIR/src-tauri/target/release/bundle/macos/Atelier.app"

if [ "$SKIP_TESTS" = false ]; then
  pnpm test:space-lens
  pnpm test:skills-manager
  pnpm test:services
  pnpm lint
  pnpm lint:rust
  pnpm test:rust
fi

pnpm tauri build --bundles app

osascript -e 'tell application "Atelier" to quit' 2>/dev/null || true
sleep 1
pkill -x atelier-desktop 2>/dev/null || true

rm -rf "$DEST"
ditto "$BUNDLE" "$DEST"

codesign --force --deep --sign "$SIGN_IDENTITY" --identifier "$APP_ID" "$DEST"
codesign --verify --deep --strict "$DEST"
echo "Installed & verified $DEST ($APP_ID)"

if [ "$OPEN_AFTER" = true ]; then
  open "$DEST"
fi
