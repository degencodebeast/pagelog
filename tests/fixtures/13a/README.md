# Fixtures for ticket 13a (release flow)

- `axios_replay.json`: the labelled axios replay copy ("Replay of a saved record",
  GHSA-fw8c-xr5c-95f9). Versions 1.13.5, 1.13.6 and 1.14.0, their `time` entries, `created`
  and the 1.14.1 `time` entry come from the real full registry record that the S7 npm run
  below fetched on 2026-11-27 (emails, maintainers and contributors removed). 1.14.1 itself
  is gone from the registry, so its entry is staged from the sources below. It is the
  `package.json` of 1.14.0 with two changes: `"plain-crypto-js": "^4.2.1"` is added to
  `dependencies`, and the `"prepare": "husky"` script is absent. Every other `package.json`
  field, including `repository`, equals 1.14.0. No registry metadata is staged for 1.14.1
  (`_npmUser`, `dist`, `_id`, `_nodeVersion`, `_npmVersion`, `_hasShrinkwrap`, `directories`,
  `gitHead`). So the entry has no trusted publisher and no provenance attestation, and the
  rule `trusted_publisher_dropped` reads both facts from that absence. Sources for it:
  StepSecurity ("no OIDC binding and no gitHead") and derp.ca ("No GitHub commit, tag, or
  OIDC binding exists for either malicious version"), both listed below. `directories` is npm
  publish metadata, not `package.json`.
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

## Sources of the staged axios 1.14.1 entry

- StepSecurity, https://www.stepsecurity.io/blog/axios-compromised-on-npm-malicious-versions-drop-remote-access-trojan
  : the published diff of 1.14.0 to 1.14.1 (the dependency line and the removed `prepare`
  script), and "no trustedPublisher, no gitHead".
- https://www.derp.ca/research/axios-npm-supply-chain-rat/ : "No GitHub commit, tag, or OIDC
  binding exists for either malicious version".
- ReversingLabs, https://secure.software/npm/packages/axios/malware/1.14.1 : the dependency
  and the husky removal are the sole change besides the version bump. Manifest SHA-256
  `5e3e89c7351f385e36bb70286866a62957cc1aaab195539edb8c7bb62968a137`. This is a reference
  only; no test checks it.
- The axios post-mortem, axios#10636: names `plain-crypto-js@4.2.1` (the version only, not
  the manifest line).
