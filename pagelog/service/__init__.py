"""The `pagelog` web service (B7): `/`, `POST /check`, `/verify/*`, `/demo/pricing`, `/cron`, `/tg`.

Every call to another module goes through `pagelog.core.interfaces`. Pages are server-rendered
HTML with no JavaScript, styled by `pagelog/design/`.

Start on hack-pagelog (TC60: never a plain `uv run`; after the DNS allowlist it needs PyPI and
fails). The working folder is the code folder (Q-11-3), the port is 8080:

    sprite-env services create pagelog \
        --cmd /home/sprite/pagelog-src/.venv/bin/uvicorn \
        --args "pagelog.service.app:app,--host,0.0.0.0,--port,8080" \
        --dir /home/sprite/pagelog-src --http-port 8080

Jobs started by `/cron` and `/tg` run as `<venv>/bin/pagelog ...` next to the Python that runs
the service, so they never call `uv` either.
"""
