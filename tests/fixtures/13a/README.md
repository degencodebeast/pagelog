# Fixtures for ticket 13a (release flow)

- `axios_replay.json`: the labelled axios replay copy ("Replay of a saved record",
  GHSA-fw8c-xr5c-95f9). Versions 1.13.5, 1.13.6 and 1.14.0, their `time` entries, `created`
  and the 1.14.1 `time` entry come from the real full registry record that the S7 npm run
  below fetched on 2026-11-27 (emails, maintainers and contributors removed). 1.14.1 itself
  is gone from the registry, so its entry is staged from the incident sources: the axios
  post-mortem (axios#10636) says 1.14.1 added `plain-crypto-js@4.2.1`; the StepSecurity
  write-up says no tag or commit matches 1.14.1 and that it had no trusted publisher and no
  `gitHead`. The staged dependency entry is exactly `"plain-crypto-js": "4.2.1"`, as the
  sources show it; no range string is staged.
  `dist-tags.latest` is set to 1.14.1, as at the time of the incident.
- `axios_tags.synthetic.json`: synthetic, labelled tag list (v1.14.0 exists, v1.14.1 does not).
- `testpkg_record.synthetic.json`: synthetic, labelled record of the Pagelog test package
  takes 1.0.0 (clean) and 1.0.1 (new dependency, install script, README injection lines).
- `osv_axios_1.14.1.synthetic.json`: synthetic OSV reply shape with a placeholder summary.
- `release_page.synthetic.md`: synthetic release notes page.
- `s7/before`, `s7/after` (seam S7): written by real npm 11.8.0 runs, read only, no token, no
  install script. Run 1 in an empty folder: `npm install axios@1.14.0 --package-lock-only
  --ignore-scripts --no-audit --no-fund --fetch-retries=0` (25 GETs to registry.npmjs.org,
  all 200). The range was then set back to `^1.13.5` in `package.json` and in
  `packages[""]`, as the demo repo has it; this is `before`. Run 2 on `before`:
  `npm install axios@1.14.0 --save-exact --package-lock-only --ignore-scripts --no-audit
  --no-fund --prefer-offline` (no network call, cache hits only); this is `after`.
