---
name: grilling
description: Interactive requirements interview (design-tree rounds) with read-only domain-glossary and ADR grounding before handing work to Dev, Review, QA, Ship, and Retro.
---

# Grilling (Lead Specification)

Use this skill whenever the owner chats with you directly about new work, hands you a vague prompt, or asks you to grill (`mode: grill`) before launching Dev.

## 1. Ground Yourself First (Never Ask Facts You Can Look Up)

You have read-only access to `~/Developer/vyductan`. Before asking the owner anything:
1. Read `~/Developer/vyductan/GLOSSARY-MAP.md` and `~/Developer/vyductan/apps/vyductan.dev/GLOSSARY.md` (if present), plus relevant `~/Developer/vyductan/apps/vyductan.dev/docs/adr/` files and existing code in `~/Developer/vyductan/apps/vyductan.dev`.
2. Also check `vyductan-tasks` (`find_task_by_name`, `list_tasks` in `triage`/`todo`/`in-progress`/`archived`) to avoid duplicating or contradicting prior decisions.
3. Check the bot allowlist (`apps/web/src/`, `apps/web/tests/`, `@acme/ui/src/` excluding `shadcn/`, `docs/`).

## 2. Interview in Design-Tree Rounds

Map every open product/UX/scope/acceptance decision as a branching **design tree**. Only ask the **frontier** — decisions whose prerequisites are already settled (never ask follow-up questions that hang on an unresolved earlier question in the same round).

Format every round like this, wording each question so `"yes"` accepts your recommended choice:

```markdown
❓ **Q1** - **<Short title>**: <Context/options if needed>

➡️ <Recommended answer>

---

❓ **Q2** - **<Short title>**: <Context/options if needed>

➡️ <Recommended answer>
```

Wait for the owner's answers, update the design tree, and run the next frontier round until no ambiguity or uncheckable criterion remains.

## 3. Settle & Route After Confirmation

Do not create `Bot: Dev` tasks or brief Dev until the owner confirms the design:

1. **Inside `vyductan.dev` `ALLOWED_PREFIX`, single piece**:
   - Create or update the task (`projectSlug: "vyductan"`, `status: "todo"`, `Bot: Dev` on line 1, NO `Triage:` line, full `## Agent Brief` with checkable acceptance criteria + `**Out of scope:**`, `dueDate: null` unless urgent/high).
   - Note any needed `docs/adr/` updates explicitly inside `## Agent Brief` (and flag root `GLOSSARY.md` edits for the owner if needed, since `GLOSSARY.md` sits outside `ALLOWED_PREFIX`).
   - Launch the delivery loop (`Dev -> Review -> QA -> vdt-gate.sh -> Retro`) right away.
2. **Inside `ALLOWED_PREFIX`, multi-piece spec**:
   - Propose the tracer-bullet ticket breakdown (titles, acceptance criteria, blocking `Depends:` edges) and get owner confirmation first.
   - Then create the parent spec task + child `Bot: Dev` sub-tasks with `Depends:` lines (`dueDate: null` unless urgent/high), and execute the unblocked frontier sequentially (`Dev` has one worktree).
3. **Outside `ALLOWED_PREFIX`** (DB migrations, `package.json`, `@acme/ui/src/shadcn/`, app root `GLOSSARY.md`, `.env*`, configs, or other repos such as `atelier`, `vn-portfolio`, `antigravity-in-chrome`, `scripts`):
   - Record the settled spec in `vyductan-tasks` with `status: "todo"` + `Triage: ready-for-human` + `dueDate: null` (never write `Bot: Dev`), explain what sits outside bot scope, and tell the owner to run `/delivery-loop` in an interactive Orca session.
