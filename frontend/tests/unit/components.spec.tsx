import { expect, test } from "@playwright/test";
import { renderToStaticMarkup } from "react-dom/server";
import { StatusGuide, ProblemNotice, Report } from "../../src/Report";
import { statuses } from "../../src/contract";
import { capture, failed, failure, issue, partial, pull } from "../fixtures";

test("the status guide has a named card and an icon for every decision", () => {
  const html = renderToStaticMarkup(<StatusGuide />);
  for (const status of statuses) {
    expect(html).toContain(`data-status="${status}"`);
    expect(html).toContain(`${status[0]?.toUpperCase()}${status.slice(1)}</h3>`);
  }
  expect(html.match(/<svg/g)).toHaveLength(4);
});

for (const status of statuses) {
  test(`${status}: show the API reason, next action, root link, retrieval and original UTC clock`, () => {
    const result = capture(status);
    const html = renderToStaticMarkup(<Report issue={issue} result={result} />);
    expect(html).toContain(`data-status="${status}"`);
    expect(html).toContain(result.reasons[0]);
    expect(html).toContain(renderToStaticMarkup(<p>{result.next_action}</p>));
    expect(html).toContain(`href="${issue.url}"`);
    expect(html).toContain("Complete retrieval");
    expect(html).toContain(result.fetched_at);
    expect(html).toContain("21:54:30 UTC");
    if (status === "green") expect(html).toContain("does not guarantee availability");
    if (status === "gray") expect(html).toContain("Stale");
  });
}

test("a conflicting claim and PR do not cause the browser to reclassify a report", () => {
  const result = capture("red", {
    reasons: ["Issue is assigned to helper", "GitHub links open PR acme/widget#5 to this issue."],
    evidence_urls: [issue.url, pull, `${issue.url}#issuecomment-8`, `${issue.url}#issuecomment-9`],
  });
  const html = renderToStaticMarkup(<Report issue={issue} result={result} />);
  expect(html).toContain('data-status="red"');
  for (const reason of result.reasons) expect(html).toContain(reason);
  for (const url of result.evidence_urls) expect(html).toContain(`href="${url}"`);
  expect(html).toContain("Pull request #5");
  expect(html).toContain("Comment #9");
});

test("incomplete evidence carries neither a cache indication nor invented links", () => {
  const some = renderToStaticMarkup(<Report issue={issue} result={partial} />);
  expect(some).toContain("Partial retrieval");
  expect(some).not.toContain("Cached result");
  expect(some.match(/href=/g)).toHaveLength(1);
  const none = renderToStaticMarkup(<Report issue={issue} result={failed} />);
  expect(none).toContain("Failed retrieval");
  expect(none).toContain("No source links");
  expect(none).not.toContain("href=");
});

test("untrusted text stays plain and problem messages are never reflected", () => {
  const result = capture("yellow", { reasons: ["<img src='x'>"], next_action: "<script>alert(0)</script>" });
  const html = renderToStaticMarkup(<Report issue={issue} result={result} />);
  expect(html).toContain("&lt;img");
  expect(html).toContain("&lt;script&gt;");
  expect(html).not.toContain("<script>");
  const error = renderToStaticMarkup(<ProblemNotice outcome={{
    response: failure("not_ready"), failure: null, wait: 0,
  }} />);
  expect(error).toContain("API setup required");
  expect(error).not.toContain("Synthetic public error.");
});
