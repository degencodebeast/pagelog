# Feature map

One file per scene. Each file lists the screens and every action the user takes on each screen. A screen counts as built only after a real drive shows it; code alone does not count. Default mode can only prove scenes marked "built". "Not driven live yet" means the code exists but no real drive has shown the screen.

| Scene | File | Status |
|---|---|---|
| Hook (0:00) | none: narration over staged tabs, no user action | n/a ((tabs are staged by hand)) |
| Judge path (README top) | [home-recheck-box.md](home-recheck-box.md) | not driven live yet; `live pages` reads `/` (proven offline only) |
| Setup (0:20) | [setup.md](setup.md) | not driven live yet |
| Live run (0:35) | [live-test-package-run.md](live-test-package-run.md) | not driven live yet |
| Tap and PR (1:20) | [one-tap-pin-pr.md](one-tap-pin-pr.md) | not driven live yet |
| Assumed breach (1:40) | [assumed-breach.md](assumed-breach.md) | not driven live yet |
| Real incident (2:10) | [axios-replay.md](axios-replay.md) | built (default mode); live after sitting 1 |
| Proof (2:30) | [verify-pass-and-mismatch.md](verify-pass-and-mismatch.md) | not driven live yet; `live pages` reads `/verify/<receipt>` for PASS (proven offline only) |
| Close (2:50) | none: no action on screen | n/a |
| Fallback: page loop | [page-loop-fallback.md](page-loop-fallback.md) | partly built: `pagelog check` runs; default mode proves it on fixtures |

Update a file when its scene changes. Run `/maintain-verification-skill` after each merge batch and.
