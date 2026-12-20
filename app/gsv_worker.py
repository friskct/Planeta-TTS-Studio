"""Authenticated launcher wrapper for GPT-SoVITS api_v2.py."""
from __future__ import annotations

import hmac
import os
import sys
from pathlib import Path

from fastapi import Request
from fastapi.responses import JSONResponse
import uvicorn

_ALLOWED_HOSTS = {"127.0.0.1", "localhost"}


def _strip_port(host: str) -> str:
    h = host.strip().lower()
    if h.startswith("["):
        end = h.find("]")
        return h[1:end] if end > 0 else h
    return h.split(":", 1)[0]


def main() -> int:
    token = os.environ.get("PLANETA_GSV_TOKEN", "")
    if not token:
        print("[오류] PLANETA_GSV_TOKEN이 설정되지 않아 엔진을 시작하지 않아요.", flush=True)
        return 1

    cwd = Path.cwd().resolve()
    sys.path[:0] = [str(cwd), str(cwd / "GPT_SoVITS")]

    import api_v2  # noqa: E402

    @api_v2.APP.middleware("http")
    async def planeta_auth_middleware(request: Request, call_next):
        if request.url.path == "/control":
            return JSONResponse(status_code=403, content={"detail": "forbidden"})
        host = request.headers.get("host", "")
        if _strip_port(host) not in _ALLOWED_HOSTS:
            return JSONResponse(status_code=403, content={"detail": "forbidden"})
        provided = request.headers.get("x-planeta-token", "")
        if not provided or not hmac.compare_digest(provided, token):
            return JSONResponse(status_code=403, content={"detail": "unauthorized"})
        return await call_next(request)

    uvicorn.run(app=api_v2.APP, host=api_v2.host, port=api_v2.port, workers=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
