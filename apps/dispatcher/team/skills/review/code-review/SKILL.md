---
name: code-review
description: Two-axis qualitative code review for vyductan.dev diffs (Standards + Fowler code smells vs Spec + scope creep). Run alongside blast-radius on every Review pass.
---

# Two-Axis Code Review

Review the pinned diff (`git -C "$W" diff origin/main...HEAD`, where `W` is the task's assigned worktree `~/Developer/vyductan-wt/wt-<id8>`) along two strictly separate axes: **Standards** and **Spec**. Do not merge, average, or rerank findings across axes.

## Axis 1: `## Standards`

Read the project's documented conventions in `"$W"` first (skip files missing at `HEAD`):
- `CODING_STANDARDS.md`
- `GLOSSARY.md`
- `docs/adr/` entries relevant to the touched subsystem

Audit every hunk against:
1. **Documented repo rules** (`CODING_STANDARDS.md`, `GLOSSARY.md` terms and `_Avoid_` synonyms, pinned versions in `docs/adr/`). Mark violations of explicit documented rules as **Hard violation** (blocks `VERDICT: pass`).
2. **Fowler code-smell baseline** (mark as **Judgement call**; a documented repo rule always overrides a smell, and skip anything already enforced by `eslint`, `prettier`, `tsc`, or `check-services-boundary.mjs`):
   - **Mysterious Name**: symbol name hides what it does or holds -> rename cleanly.
   - **Duplicated Code**: same logic shape repeated across hunks/files -> extract shared helper.
   - **Feature Envy**: helper reaches deeply into another module's data -> move beside its data.
   - **Data Clumps**: identical param groups keep travelling together -> name a type.
   - **Primitive Obsession**: raw string/number standing in for a domain concept -> use domain type.
   - **Repeated Switches**: identical tag switch repeated in multiple places -> use shared map/table.
   - **Shotgun Surgery**: one small change scatters edits across unrelated files -> co-locate cohesive logic.
   - **Divergent Change**: one module modified for multiple unrelated reasons -> split concerns.
   - **Speculative Generality**: unused options, hooks, or wrappers built for unrequested needs -> delete.
   - **Message Chains**: deep `a.b().c().d()` chains coupling callers -> expose direct accessor.
   - **Middle Man**: pass-through wrapper adding indirection without policy -> inline/call direct.
   - **Refused Bequest**: subtype/adapter ignoring or breaking its contract -> split interface/composition.

Note clearly under `## Standards`: each finding with `file:line`, classification (`Hard violation` vs `Judgement call`), and why. Judgement calls alone only block `VERDICT: pass` if they create a real bug or serious maintainability hazard; otherwise list them as non-blocking notes or `Proposals`.

## Axis 2: `## Spec`

Compare `git -C "$W" log --oneline origin/main..HEAD` and the full diff against the task's brief and `## Agent Brief` acceptance criteria:
1. Judge each acceptance criterion explicitly as `met`, `not met`, or `cannot tell` with exact code/test evidence (quote file + symbol/behavior).
2. Report:
   - (a) **Missing / partial requirements** requested in the brief (`VERDICT: fail`).
   - (b) **Scope creep**: behavior or edits not requested in the brief (`VERDICT: fail` if outside allowlist or risky; otherwise require clean justification).
   - (c) **Wrong implementation**: code appears wired for the criterion, yet misses an edge case or state transition described in the brief (`VERDICT: fail`).

## Output shape

Keep both sections separate in your final report:
- `## Standards` — hard violations + judgement calls, ending with `Standards summary: <N> hard violation(s), <M> judgement call(s).`
- `## Spec` — per-criterion table/list + gaps/scope-creep, ending with `Spec summary: <passed>/<total> criteria met, <K> gap(s)/scope-creep.`
