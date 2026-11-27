# Fixtures for ticket 19 (the assumed-breach check)

Recorded (copied, not edited):

- `refusal_bodies.json`: the three gateway 403 message texts, byte for byte the same as
  `tests/fixtures/05a/refusal_bodies.json`. Source: that folder's README (text saved in the
  full-loop report and the connector probe notes; no new live call). The check uses two of them.

Staged (written by the build session, NOT recorded replies):

- Which of the recorded texts Box returns for a DELETE and which for a new-version upload is
  not recorded. The tests serve `endpoint is blocked by policy` for the DELETE and
  `endpoint is not in allowed list` for the upload. This pairing is staged. The live run at
  sitting 2 shows the real pairing.
- The full JSON body of a gateway 403 is UNKNOWN: the Fly.io connector policy docs (as read in
  the build's research notes, section "What a refused call returns") give only the message
  text. The tests serve the text alone as the body, as `tests/fixtures/05a` does.
- The Box file-metadata reply (`{"sha1": ...}`), the 2xx replies for a passed delete or
  overwrite, and the DNS failure (a resolver "name not found" error) are staged in the test code.
- `network_on.staged.json`, `network_off.staged.json`: hand-written `network.json` shapes for
  `deploy/lock_runtime.py policy-on` (on: a rules list with a domain rule; off: an empty list).
  The first mirrors `deploy/dns-policy.json`; neither is a recorded Sprite file.
