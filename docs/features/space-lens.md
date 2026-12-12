# Space Lens Reference

## Auto-Clean LaunchAgent

- `~/Library/LaunchAgents/com.vyductan.spacelens.autoclean.plist` launches `/Applications/Atelier.app/Contents/MacOS/atelier-desktop --auto-clean`.
- Keep `/Applications/Atelier.app` signed with `dev.vyductan.atelier` via `pnpm app:install` so macOS Full Disk Access permissions persist across rebuilds.

## Live macOS Leftover / Vendor Inspection

Run ignored live-filesystem tests in `apps/atelier-desktop/src-tauri` when debugging app leftover matching or vendor grouping:

```bash
STANDALONE_ONLY=1 LEFTOVER_FILTER=a,b APP_FILES_PATH=/Applications/<App>.app \
  cargo test --lib --manifest-path apps/atelier-desktop/src-tauri/Cargo.toml \
  inspect_live_leftovers -- --ignored --nocapture
```

Set `DUMP_VENDORS=1` to dump installed apps grouped by vendor.
