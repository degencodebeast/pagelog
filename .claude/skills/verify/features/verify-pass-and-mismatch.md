# `/verify` PASS and MISMATCH

Status: not built (tickets 06, 07, 15, 22).

## Sub-features

Screens: browser on `/verify`; laptop terminal. Actions, not built:

- Open `/verify`.
- Download the copy and the receipt.
- Edit one byte of the copy.
- Run `pagelog verify --files <copy> <previous> <receipt>`; read PASS, then MISMATCH with the hash prefix.

## How to get to it (user POV)

Follow a `/verify/<receipt id>` link from `/` or from an alert.

## Driving it with verify.py

Default mode: run `pagelog verify --files` on saved fixtures twice (intact: PASS; one byte changed: MISMATCH with the 16-hex prefix). Live: the same on a real receipt, plus the browser page.

## Gotchas

- The hash covers named bytes (body or whole file). Check which one the receipt says.
