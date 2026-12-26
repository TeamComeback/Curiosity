# Changelog

Every change is entered here: date, agent, what changed, why, and how to undo it (The Standard, Art. III).

## 2026-11-28 — HQ halt check (Claude, at the owner's direction)
- **What:** every workflow job now starts with `if: vars.HQ_HALT != 'true'`. While the repository (or organisation) variable `HQ_HALT` is `true`, all runs are skipped cleanly (shown as skipped, not failed).
- **Why:** The Standard, Article I, the single global stop. Skipping rather than failing avoids tripping the three-consecutive-failures trigger.
- **Undo:** revert this pull request. To halt: set `HQ_HALT` to `true` under Settings → Secrets and variables → Actions → Variables. To resume: delete it or set it to anything else.
