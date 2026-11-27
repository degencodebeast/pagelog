# `/verify` PASS and MISMATCH

Status: not driven live yet. The service serves `/verify/<id>` (`pagelog/service/app.py:169-193`) and `pagelog verify` exists (`pagelog/cli.py:183`).

## Sub-features

Screens: browser on `/verify`; laptop terminal. Actions, none driven live yet:

- Open `/verify`.
- Download the copy and the receipt.
- Edit one byte of the copy.
- Run `pagelog verify --files <copy> <previous> <receipt>`; read PASS, then MISMATCH with the hash prefix.

## How to get to it (user POV)

Follow a `/verify/<receipt id>` link from `/` or from an alert.

## Driving it with verify.py

Default mode: run `pagelog verify --files` on saved fixtures twice (intact: PASS; one byte changed: MISMATCH with the 16-hex prefix). Live: the same on a real receipt, plus the browser page. `verify.py live pages --live` covers only the first action: `GET /verify/<receipt>` is 200 and shows PASS. Downloads, the byte edit and `pagelog verify` are not driven.

## Gotchas

- The hash covers named bytes (body or whole file). Check which one the receipt says.
