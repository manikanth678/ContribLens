"""Versioned HTTP boundary for a single public GitHub issue."""

import asyncio
import json
import os
import re
from collections.abc import Callable

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.exceptions import HTTPException
from starlette.requests import ClientDisconnect

from api.models import PROBLEMS, Failure, IssueRequest, Probe, Success, failure
from api.service import InvestigationService

BODY_LIMIT = 1024
BODY_TIMEOUT = 5.0
JSON_TYPE = re.compile(r'application/json(?:\s*;\s*charset\s*=\s*(?:utf-8|"utf-8"))?', re.IGNORECASE | re.ASCII)


def _unique_keys(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate JSON key")
    return obj


def _invalid_constant(value):
    # Python's JSON decoder accepts NaN and infinities by default.
    raise ValueError("Invalid JSON number")


async def _read_issue(request: Request) -> IssueRequest | Failure:
    # Bound the actual stream before decoding, even without a Content-Length.
    if request.scope["query_string"]:
        return failure("invalid_request")
    types = request.headers.getlist("content-type")
    if len(types) != 1 or not JSON_TYPE.fullmatch(types[0]) or "content-encoding" in request.headers:
        return failure("unsupported_media_type")
    body = bytearray()
    try:
        lengths = request.headers.getlist("content-length")
        if lengths:
            if (len(lengths) != 1 or "transfer-encoding" in request.headers
                    or not lengths[0].isascii() or not lengths[0].isdecimal()):
                return failure("invalid_json")
            if int(lengths[0]) > BODY_LIMIT:
                return failure("body_too_large")
        async with asyncio.timeout(BODY_TIMEOUT):
            async for chunk in request.stream():
                if len(body) + len(chunk) > BODY_LIMIT:
                    return failure("body_too_large")
                body.extend(chunk)
        if lengths and len(body) != int(lengths[0]):
            return failure("invalid_json")
        data = json.loads(body.decode("utf-8"), object_pairs_hook=_unique_keys, parse_constant=_invalid_constant)
        return IssueRequest.model_validate(data)
    except ValidationError:
        return failure("invalid_request")
    except (ValueError, RecursionError, ClientDisconnect):
        return failure("invalid_json")
    except TimeoutError:
        return failure("request_timeout")


def _error(body: Failure) -> JSONResponse:
    headers = {}
    if body.error.retry_after_seconds is not None:
        headers["Retry-After"] = str(body.error.retry_after_seconds)
    return JSONResponse(body.model_dump(mode="json"), status_code=body.status_code, headers=headers)


def _errors(*codes: int) -> dict:
    responses = {code: {
        "model": Failure,
        "description": " ".join(f"`{key}`: {message}" for key, (status, message) in PROBLEMS.items()
                                if status == code and key != "not_found"),
    } for code in codes}
    for code in (429, 503):
        if code in responses:
            responses[code]["headers"] = {"Retry-After": {
                "description": "Minimum seconds to wait when throttled or busy.",
                "schema": {"type": "integer", "minimum": 1},
            }}
    return responses


def create_app(*, transport_factory: Callable[[], httpx.BaseTransport] | None = None) -> FastAPI:
    service = InvestigationService(os.getenv("GITHUB_TOKEN", "").strip(), transport_factory)
    app = FastAPI(
        title="ContribLens investigation API", version="1.0.0",
        docs_url=None, redoc_url=None, redirect_slashes=False,
        telemetry={"auto_configure": False, "tracing": False, "metrics": False, "logs": False},
    )

    @app.middleware("http")
    async def public_responses(request: Request, call_next):
        try:
            response = await call_next(request)
        except Exception:  # noqa: BLE001 - last line of defense before ASGI exception logging
            # Exception text and validation inputs can contain credentials or private URLs.
            response = _error(failure("internal_error"))
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.exception_handler(HTTPException)
    async def route_error(request: Request, exc: HTTPException):
        response = _error(failure("method_not_allowed" if exc.status_code == 405 else "not_found"))
        if exc.headers and "Allow" in exc.headers:
            response.headers["Allow"] = exc.headers["Allow"]
        return response

    @app.get("/health", operation_id="health")
    async def health() -> Probe:
        """Check HTTP liveness without contacting GitHub."""
        return Probe(status="ok")

    @app.get("/ready", operation_id="ready", response_model=Probe, responses={
        503: {"model": Failure, "description": PROBLEMS["not_ready"][1]},
    })
    async def ready():
        """Check local configuration. This does not validate permissions or consume quota."""
        return Probe(status="ready") if service.ready else _error(failure("not_ready"))

    @app.post(
        "/v1/investigate", operation_id="investigateIssue", response_model=Success,
        responses=_errors(400, 404, 408, 413, 415, 422, 429, 500, 502, 503, 504),
        openapi_extra={"requestBody": {
            "required": True,
            "description": "One JSON object, up to 1024 bytes. No query parameters.",
            "content": {"application/json": {"schema": IssueRequest.model_json_schema()}},
        }},
    )
    async def investigate(request: Request):
        """Investigate a public issue. A partial result is always Gray; check retrieval_status."""
        issue = await _read_issue(request)
        if isinstance(issue, Failure):
            return _error(issue)
        # After the complete body the next ASGI receive signals a client disconnect.
        # Uvicorn does not cancel the endpoint automatically when the peer goes away.
        async with asyncio.TaskGroup() as group:
            disconnect = group.create_task(request.receive())
            outcome = await service.investigate(issue, disconnect=disconnect)
            disconnect.cancel()
        return _error(outcome) if isinstance(outcome, Failure) else outcome

    return app


app = create_app()
