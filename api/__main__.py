"""Local-only entry point with no request URL logging or trusted proxy headers."""

import uvicorn

if __name__ == "__main__":
    uvicorn.run(
        "api.app:app", host="127.0.0.1", port=8000, workers=1,
        access_log=False, proxy_headers=False, server_header=False, ws="none",
        limit_concurrency=32, timeout_keep_alive=5,
    )
