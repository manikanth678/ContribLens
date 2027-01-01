import type { Outcome } from "./client";
import { type Investigation, type Issue, parseSource, type Status, statuses } from "./contract";
import { Icon } from "./Icon";

const states = {
  green: {
    name: "Green",
    guide: "No competing work observed. Check in before starting.",
    heading: "No competing work observed",
    limit: "The checked sources can miss work. Green does not guarantee availability.",
  },
  yellow: {
    name: "Yellow",
    guide: "Possible interest or an open question. Ask before starting.",
    heading: "Check before starting",
    limit: "An offer, hold or reference can signal interest without confirming ownership.",
  },
  red: {
    name: "Red",
    guide: "Assigned, closed, or covered by other work. Review the evidence.",
    heading: "Existing work or a closed issue",
    limit: "The evidence may cover only part of the issue. Check the scope before contributing.",
  },
  gray: {
    name: "Gray",
    guide: "Stale or incomplete evidence. Recheck or ask a maintainer.",
    heading: "Stale or inconclusive evidence",
    limit: "The evidence cannot establish whether someone is working on this issue.",
  },
};

function StatusIcon({ status }: { status: Status }) {
  return <span className="status-icon"><Icon name={status} size={23} /></span>;
}

export function StatusGuide() {
  return (
    <section className="guide" aria-labelledby="guide-title">
      <h2 id="guide-title">Status guide</h2>
      <div className="cards">
        {statuses.map((status) => (
          <article className="card" data-status={status} key={status}>
            <h3><StatusIcon status={status} />{states[status].name}</h3>
            <p>{states[status].guide}</p>
          </article>
        ))}
      </div>
    </section>
  );
}

const utc = new Intl.DateTimeFormat("en-US", {
  timeZone: "UTC", year: "numeric", month: "short", day: "numeric",
  hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23",
});

function Source({ url, issue }: { url: string; issue: Issue }) {
  const source = parseSource(url);
  if (!source) return null;
  const { repository, number, kind, id } = source;
  const labels = {
    issue: `Issue #${number}`,
    comment: `Comment #${id}`,
    pull: `Pull request #${number}`,
    review: `Review #${id} on PR #${number}`,
    discussion: `Discussion #${number}`,
  };
  return (
    <li>
      <a href={url} target="_blank" rel="noopener noreferrer" tabIndex={0}>
        <Icon name={kind} size={18} />
        <span>
          {labels[kind]}
          {repository.toLowerCase() !== issue.repository.toLowerCase() && <small>{repository}</small>}
          <span className="sr-only"> (opens in a new tab)</span>
        </span>
        <Icon name="arrow" size={16} />
      </a>
    </li>
  );
}

function EvidenceList({ values, issue }: { values: string[]; issue?: Issue }) {
  const items = (subset: string[]) => (
    <ul className={issue ? "links" : "reasons"}>
      {subset.map((value) => issue
        ? <Source key={value} url={value} issue={issue} />
        : <li key={value}>{value}</li>)}
    </ul>
  );
  const limit = 4;
  const remaining = values.length - limit;
  return (
    <>
      {items(values.slice(0, limit))}
      {remaining > 0 && (
        <details>
          <summary>{remaining} more {issue ? "source" : "reason"}{remaining > 1 && "s"}</summary>
          {items(values.slice(limit))}
        </details>
      )}
    </>
  );
}

export function Report({ issue, result }: { issue: Issue; result: Investigation }) {
  const { status, retrieval_status: retrieval, fetched_at: checked } = result;
  const state = states[status];
  const heading = retrieval === "partial" ? "Some sources could not be checked"
    : retrieval === "failed" ? "Evidence retrieval failed" : state.heading;
  const urls = [...new Set(result.evidence_urls)];
  return (
    <article className="report panel" aria-labelledby="issue-title" data-status={status}>
      <header className="report-header">
        <h2 id="issue-title">{issue.repository} <span>#{issue.number}</span></h2>
        <div className="checked">
          <Icon name="clock" size={16} />
          <span>Last checked <time dateTime={checked} title={checked}>{utc.format(new Date(checked))} UTC</time></span>
          {result.cache.hit && <span className="cache">Cached result</span>}
        </div>
      </header>
      <div className="verdict">
        <StatusIcon status={status} />
        <div>
          <h3><span>{state.name}</span> · {heading}</h3>
          <p>{state.limit}</p>
        </div>
        <span className="retrieval">
          <Icon name="layers" size={16} />
          {retrieval[0]?.toUpperCase()}{retrieval.slice(1)} retrieval
        </span>
      </div>
      <div className="report-body">
        <div>
          <h3>What we found</h3>
          <EvidenceList values={[...new Set(result.reasons)]} />
          <section className="action">
            <h3><Icon name="next" size={19} />Suggested next action</h3>
            <p>{result.next_action}</p>
          </section>
        </div>
        <section className="sources" aria-labelledby="sources-title">
          <h3 id="sources-title">Sources <span>{urls.length}</span></h3>
          {urls.length
            ? <EvidenceList values={urls} issue={issue} />
            : <p>No source links were returned.</p>}
        </section>
      </div>
    </article>
  );
}

export function ProblemNotice({ outcome }: { outcome: Outcome }) {
  const code = outcome.response?.error?.code ?? outcome.failure;
  if (!code) return null;
  const [title, message] = describe(code);
  return (
    <section className="notice panel" role="alert">
      <Icon name="yellow" size={24} />
      <div><h2>{title}</h2><p>{message}</p></div>
    </section>
  );
}

// Keep proxy details and arbitrary response messages out of the UI.
function describe(code: string) {
  switch (code) {
    case "github_rate_limited":
      return ["GitHub rate limit reached", "Wait for GitHub’s limit to reset, then retry the investigation."];
    case "throttled":
    case "rate_limited":
      return ["Rate limit reached", "Too many investigations were requested. Retry when the wait ends."];
    case "busy":
      return ["Investigation service busy", "Another check is in progress. Retry when a slot is free."];
    case "not_ready":
      return ["API setup required", "Ask the server operator to configure GitHub access before retrying."];
    case "issue_unavailable":
      return ["Issue unavailable", "Check that the URL points to a public issue, then try again."];
    case "timeout":
    case "request_timeout":
    case "upstream_timeout":
      return ["Investigation timed out", "The check took too long. Try again in a moment."];
    case "invalid":
      return ["Unexpected API response", "The report could not be verified. Retry or check the API version."];
    case "invalid_request":
    case "invalid_json":
    case "unsupported_media_type":
    case "body_too_large":
      return ["Request rejected", "Check the public GitHub issue URL and try again."];
    case "upstream_error":
      return ["GitHub data unavailable", "The API could not verify the issue data. Try again later."];
    default:
      return ["API unavailable", "Check that the ContribLens API is running, then retry."];
  }
}
