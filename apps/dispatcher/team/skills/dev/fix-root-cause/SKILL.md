---
name: fix-root-cause
description: How Dev reproduces a vyductan.dev bug or implements a feature root-cause-first: failing test first, find first wrong decision, fix the pattern across callers, and prove red-to-green. Use for every task CoS hands you.
---

# Fix root cause

Adapted from `pstack` (poteto, MIT): `fix-root-causes`, `prove-it-works`, and `test-behavior-not-implementation`.

Every shipped line traces to the brief and verified evidence. Smallest justified diff only.

## 1. Reproduce first (test on base)

- Read the affected code in your assigned worktree (`~/Developer/vyductan-wt/wt-<id8>`) and any local test conventions (`apps/web/tests/` holds web tests, NOT `apps/web/src/`).
- Write a behavioral test (or component/unit test) covering the bug or new acceptance criterion BEFORE changing production code:
  - Test observable user/API behavior (rendered output, URL, state/error, store result), never implementation internals.
  - Note `@acme/ui` `<Field>` normalizes `undefined` to `null`: any UI control fix should handle `null` cleanly; `history.pushState`/`replaceState` must never reuse `globalThis.history.state` (`__NA` marker trap).
- Run the new test alone on the untouched base (`CI=1 pnpm -F web exec vitest run tests/<file>` or `@acme/ui`) and confirm it **fails** (`red`) for the stated reason. Record it in `.audit/agent__<id8>.tsv`.

## 2. Find the first wrong decision

- Ask why until you find the earliest wrong decision (wrong state transition, stale ref/closure, missing boundary normalization, skipped container guard `isContainerType`, missing validation).
- Distinguish **legitimate input/state** (handle cleanly at boundary) vs **impossible state** (fix the producer, don't mask downstream with silent fallbacks).
- Search siblings with Grep/Glob across `apps/web/src/` and `@acme/ui/src/` for the same bug pattern and fix sibling call sites when clearly in scope (or list under **Proposals** if out of scope).

## 3. Sequence commits & prove red -> green

- Stage and commit the failing test first (`test: reproduce <id8>`), then commit the minimal fix on top (`fix(...): ...` or `feat(...): ...`), OR clearly separate commits cleanly when adding new behavior.
- If an existing test had to be updated because it asserted the buggy behavior, NEVER silently weaken assertions: state exact old vs new assert in the commit message and report so CoS can countersign after Review audits it.
- Re-run all CI-parity checks listed in `own-the-item` on the final commit and paste the last lines of both the initial red run and final green run in your report.
