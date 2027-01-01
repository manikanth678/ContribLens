import { useEffect, useRef, useState } from "react";
import { investigate, type Outcome, timeoutMs } from "./client";
import { containsCredentials, type Issue, parseIssue } from "./contract";
import { Icon } from "./Icon";
import { ProblemNotice, Report, StatusGuide } from "./Report";
import illustration from "./investigate.svg";

const modes = [
  ["Light", "sun"],
  ["Dark", "moon"],
  ["System", "monitor"],
] as const;

function Header() {
  const help = useRef<HTMLDialogElement>(null);
  return (
    <header className="site-header">
      <div className="wrap nav">
        <span className="brand"><img width="36" height="36" alt="" src="/lens.svg" />ContribLens</span>
        <div className="nav-tools">
          <button className="help" type="button" aria-label="How it works" title="How it works" aria-haspopup="dialog"
            onClick={() => help.current?.showModal()}>
            <Icon name="book" size={18} /><span>How it works</span>
          </button>
          <fieldset className="themes">
            <legend className="sr-only">Appearance</legend>
            {modes.map(([mode, icon]) => (
              <label key={mode} title={`${mode} theme`}>
                <input type="radio" name="theme" value={mode} aria-label={mode}
                  defaultChecked={mode === "System"}
                  onChange={() => { document.documentElement.dataset.theme = mode.toLowerCase(); }} />
                <Icon name={icon} size={18} />
              </label>
            ))}
          </fieldset>
        </div>
      </div>
      <dialog ref={help} aria-labelledby="help-title">
        <div className="dialog-header">
          <h2 id="help-title">How it works</h2>
          <button type="button" aria-label="Close help" onClick={() => help.current?.close()}>
            <Icon name="close" />
          </button>
        </div>
        <h3>Start with a public issue</h3>
        <p>Copy its GitHub URL without a comment link, query or trailing slash. Never paste credentials here.</p>
        <h3>Review the evidence</h3>
        <p>The server checks assignments, the issue discussion, and pull requests discovered through links and references. The report includes the reasons for its status and links to the relevant sources.</p>
        <h3>Confirm before contributing</h3>
        <p>Green means no competing work was observed. Private work, indirect claims and other languages can be missed. Partial or failed retrieval is always Gray. Even a complete check can show stale activity.</p>
        <p>Complete results may be reused for up to a minute. The last checked time stays with the original result.</p>
      </dialog>
    </header>
  );
}

type View =
  | { kind: "idle" | "loading" }
  | { kind: "finished"; issue: Issue; outcome: Outcome };

const invalidMessage = "Use https://github.com/owner/repo/issues/123 without spaces, extra paths, queries or fragments.";
const demo = import.meta.env.MODE === "synthetic";

function duration(seconds: number) {
  if (seconds < 60) return `${seconds} ${seconds === 1 ? "second" : "seconds"}`;
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  return `${hours ? `${hours}h ` : ""}${minutes}m ${seconds % 60}s`;
}

export function App() {
  const [value, setValue] = useState("");
  const [invalid, setInvalid] = useState("");
  const [view, setView] = useState<View>({ kind: "idle" });
  const [compact, setCompact] = useState(false);
  const [wait, setWait] = useState(0);
  const deadline = useRef(0);
  const active = useRef<AbortController | null>(null);
  const input = useRef<HTMLInputElement>(null);
  const busy = view.kind === "loading";
  const waiting = wait > 0;
  const finished = view.kind === "finished";
  const report = finished ? view.outcome.response?.result : null;
  const retry = finished && (report?.retrieval_status !== "complete" || !!view.outcome.response?.error);

  useEffect(() => () => active.current?.abort(), []);

  // The server's cooldown applies across edits and new URLs. Count down
  // against a deadline so inactive tabs can catch up without issuing a POST.
  useEffect(() => {
    if (!waiting) return;
    const timer = window.setInterval(() => {
      setWait(Math.max(0, Math.ceil((deadline.current - Date.now()) / 1000)));
    }, 1000);
    return () => window.clearInterval(timer);
  }, [waiting]);

  function edit(next: string) {
    if (active.current) return;
    const sensitive = containsCredentials(next);
    setValue(sensitive ? "" : next);
    setInvalid(sensitive ? "Remove any credentials and enter only the public issue URL." : "");
    if (!next || sensitive) setCompact(false);
    if (finished) setView({ kind: "idle" });
  }

  async function submit() {
    if (active.current || wait || Date.now() < deadline.current) return;
    const issue = parseIssue(value);
    if (!issue) {
      setInvalid(value ? invalidMessage : "Enter a public GitHub issue URL to investigate.");
      input.current?.focus();
      return;
    }
    const controller = new AbortController();
    active.current = controller;
    setInvalid("");
    setView({ kind: "loading" });
    const timeout = window.setTimeout(() => controller.abort(), timeoutMs);
    try {
      const outcome = await investigate(issue, controller.signal);
      deadline.current = Date.now() + outcome.wait * 1000;
      setWait(outcome.wait);
      if (outcome.response?.result) setCompact(true);
      setView({ kind: "finished", issue, outcome });
    } finally {
      window.clearTimeout(timeout);
      active.current = null;
    }
  }

  return (
    <>
      <Header />
      <main className="wrap">
        <div className={compact ? "sr-only" : "intro"}>
          <div>
            <h1>Investigate an <span>issue</span></h1>
            <p>Check a GitHub issue for assignments, claims, and linked pull requests before you start contributing.</p>
          </div>
          <img width="360" height="206" alt="" src={illustration} />
        </div>
        <form className="search panel" noValidate aria-label="Investigate an issue" aria-busy={busy}
          onSubmit={(event) => { event.preventDefault(); void submit(); }}>
          <div className="form-heading">
            <label htmlFor="issue-url">GitHub issue URL</label>
            <span><Icon name={demo ? "info" : "globe"} size={16} />{demo ? "Synthetic demo" : "Public issues only"}</span>
          </div>
          <div className="form-controls">
            <div className="field">
              <Icon name="link" size={21} />
              <input ref={input} id="issue-url" type="text" inputMode="url" enterKeyHint="go"
                autoCapitalize="none" autoComplete="off" autoCorrect="off"
                spellCheck={false} required readOnly={busy} value={value}
                placeholder={demo ? "https://github.com/acme/widget/issues/24" : "https://github.com/org/repo/issues/1"}
                aria-invalid={!!invalid} aria-describedby={invalid ? "url-error" : "format"}
                onChange={(event) => edit(event.target.value)}
                onPaste={(event) => {
                  // Single-line inputs would otherwise silently join pasted lines.
                  if (!busy && /[\r\n]/.test(event.clipboardData.getData("text"))) {
                    event.preventDefault();
                    edit("");
                    setInvalid(invalidMessage);
                  }
                }} />
              {value && !busy && (
                <button type="button" aria-label="Clear issue URL"
                  onClick={() => { edit(""); input.current?.focus(); }}>
                  <Icon name="close" size={18} />
                </button>
              )}
            </div>
            <button className="primary" type="submit" disabled={busy || waiting}
              aria-describedby={waiting ? "retry-wait" : undefined}>
              <Icon name={busy ? "spinner" : retry ? "retry" : "search"} size={21} />
              {busy ? "Investigating…" : retry ? "Retry" : "Investigate"}
            </button>
          </div>
          <span id="format" className="sr-only">{invalidMessage}</span>
          {invalid && <p className="invalid" id="url-error" role="alert">{invalid}</p>}
          {waiting && <p className="wait" id="retry-wait" role="timer">Retry in {duration(wait)}.</p>}
          {busy && <div className="progress" />}
        </form>
        <div className={busy ? "loading" : "sr-only"} role="status" aria-atomic="true">
          {busy && "Checking public GitHub activity. This can take up to 30 seconds."}
          {report && `Investigation finished: ${report.status}. ${report.retrieval_status} retrieval. ${report.next_action}`}
          {retry && (waiting ? ` Retry in ${duration(view.outcome.wait)}.` : " You can retry now.")}
        </div>
        {finished && <ProblemNotice outcome={view.outcome} />}
        {finished && report && <Report issue={view.issue} result={report} />}
        {!busy && !finished && <StatusGuide />}
      </main>
      <footer className="wrap footer">
        <p><Icon name="info" size={17} />{demo
          ? "This demo uses local test data. Green never guarantees availability."
          : "Results are a snapshot. Green never guarantees availability."}</p>
        <a href="https://github.com/manikanth678/ContribLens" rel="noopener noreferrer" target="_blank" tabIndex={0}>
          <Icon name="branch" size={17} />View on GitHub<Icon name="arrow" size={15} />
          <span className="sr-only"> (opens in a new tab)</span>
        </a>
      </footer>
    </>
  );
}
