# Assumed breach

Status: not driven live yet.

## Sub-features

Screens: terminal on the Sprite; `/verify`; Telegram app. Actions, not built:

- Run the breach check.
- Read the 403 lines and their layers (DNS only if the DNS policy is set).
- Open the `/verify` refusal lines.
- See the alert arrive in Telegram.

## How to get to it (user POV)

Run `pagelog breach-check` on the Sprite, then open `/verify` and Telegram.

## Driving it with verify.py

Live only (Box delete and overwrite attempts need the Sprite and gateway). Capture the terminal text, the refusal count, and the Telegram screenshot with the message id.

## Gotchas

- Never retry after a 403. Report it.
- Mask connection ids in the captured error text.
