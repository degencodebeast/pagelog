# Fixtures for the page loop (the 17 labelled cases, offline part)

- `demo_pricing_v1.md`: the real test page body saved in the full-loop run (case 8 base).
- `page_base.md`: a synthetic page shaped like a rules and pricing page. Synthetic, labelled. Every
  edit in `cases.json` is ours, applied as text replacements by the tests.
- `cases.json`: cases 1 to 14. `expected` is what the frozen rules give; `labelled_set_says` is shown
  only where the labelled-set rules name another word (cases 3 and 4). `score` is the fake scorer's
  answer; `scored` says whether the scorer must be called.
- `failure_items.json`: cases 15 to 17, the Apify dataset item for each failed fetch.
- `apify_run_ok.json`: a SUCCEEDED run (placeholder ids).
