# Feature map

One file per scene. Each file lists the screens and every action the user takes on each screen. A screen that only reads still counts as not built until code shows it. Default mode can only prove scenes marked "built". Status below is honest as of the walking skeleton (`pagelog check` only).

| Scene (shot list v4) | File | Status |
|---|---|---|
| Hook (0:00) | none: narration over staged tabs, no user action | n/a (the rehearsal stages the tabs) |
| Judge path (README top) | [home-recheck-box.md](home-recheck-box.md) | not built |
| Setup (0:20) | [setup.md](setup.md) | not built |
| Live run (0:35) | [live-test-package-run.md](live-test-package-run.md) | not built |
| Tap and PR (1:20) | [one-tap-pin-pr.md](one-tap-pin-pr.md) | not built |
| Assumed breach (1:40) | [assumed-breach.md](assumed-breach.md) | not built |
| Real incident (2:10) | [axios-replay.md](axios-replay.md) | not built |
| Proof (2:30) | [verify-pass-and-mismatch.md](verify-pass-and-mismatch.md) | not built |
| Close (2:50) | none: no action on screen | n/a |
| Fallback: page loop | [page-loop-fallback.md](page-loop-fallback.md) | partly built: `pagelog check` runs; default mode proves it on fixtures |

Update a file when its ticket merges. Run `/maintain-verification-skill` after each merge batch and before each rehearsal take.
