"""The public wire format. Collector records, signals and raw errors stay server-side."""

from typing import Annotated, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)

from backend.inputs import parse_issue


class Model(BaseModel):
    model_config = ConfigDict(
        extra="forbid", frozen=True, hide_input_in_errors=True,
        json_schema_serialization_defaults_required=True,
    )


class IssueRequest(Model):
    url: str = Field(
        strict=True, max_length=200, examples=["https://github.com/acme/widget/issues/23"],
        description="Canonical HTTPS github.com issue URL, number 1–2147483647, no query, fragment or trailing slash.",
        json_schema_extra={"format": "uri"},
    )

    @field_validator("url")
    @classmethod
    def canonical_issue(cls, url: str) -> str:
        # parse_issue also accepts CLI conveniences such as comment anchors.
        owner, repo, number = parse_issue(url)
        if url != f"https://github.com/{owner}/{repo}/issues/{number}" or number > 2**31 - 1:
            raise ValueError("Expected a canonical GitHub issue URL and GraphQL Int number")
        return url.lower()


class Probe(Model):
    status: Literal["ok", "ready"]


class CacheInfo(Model):
    hit: bool
    expires_at: AwareDatetime | None = Field(description="UTC expiry, or null when not cacheable.")


SourceURL = Annotated[str, Field(pattern=r"^https://github\.com/", json_schema_extra={"format": "uri"})]


class Investigation(Model):
    """A public projection at fetched_at. Incomplete retrieval always means Gray."""

    status: Literal["green", "yellow", "red", "gray"]
    reasons: tuple[str, ...] = Field(min_length=1)
    evidence_urls: tuple[SourceURL, ...]
    next_action: str
    retrieval_status: Literal["complete", "partial", "failed"]
    fetched_at: AwareDatetime = Field(description="Original UTC capture time, including on cache hits.")
    cache: CacheInfo

    @model_validator(mode="after")
    def check_abstention(self):
        if self.retrieval_status != "complete" and (
            self.status != "gray" or self.cache.hit or self.cache.expires_at is not None
        ):
            raise ValueError("Incomplete evidence must be uncached and Gray")
        return self


class Success(Model):
    result: Investigation
    error: None = None


# Only static public messages cross this boundary, including for validation failures.
PROBLEMS = {
    "invalid_json": (400, "Send one UTF-8 JSON object without duplicate keys."),
    "not_found": (404, "Endpoint not found."),
    "issue_unavailable": (404, "The public GitHub issue is unavailable."),
    "method_not_allowed": (405, "Method not allowed."),
    "request_timeout": (408, "The request body took too long to arrive."),
    "body_too_large": (413, "The request body exceeds 1024 bytes."),
    "unsupported_media_type": (415, "Send uncompressed application/json in UTF-8."),
    "invalid_request": (422, "Supply only url, a canonical https://github.com/owner/repo/issues/number URL."),
    "rate_limited": (429, "The investigation request limit has been reached."),
    "github_rate_limited": (429, "GitHub's request limit has been reached."),
    "internal_error": (500, "The investigation could not be completed."),
    "upstream_error": (502, "GitHub did not return usable public issue data."),
    "not_ready": (503, "Investigation is not configured."),
    "busy": (503, "An investigation is already running for this issue or all slots are busy."),
    "upstream_timeout": (504, "The investigation exceeded its time limit."),
}


class Problem(Model):
    code: str = Field(json_schema_extra={"enum": list(PROBLEMS)})
    message: str
    retry_after_seconds: int | None = Field(ge=1)


class Failure(Model):
    """A Gray result is included if a safe capture exists; otherwise result is null."""

    result: Investigation | None
    error: Problem

    @property
    def status_code(self) -> int:
        return PROBLEMS[self.error.code][0]


def failure(code: str, *, result: Investigation | None = None, retry_after: int | None = None) -> Failure:
    return Failure(
        result=result,
        error=Problem(code=code, message=PROBLEMS[code][1], retry_after_seconds=retry_after),
    )
