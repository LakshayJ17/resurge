"use client";

import { useEffect, useState } from "react";
import { HeroActions } from "./HeroActions";
import { ReportChapter } from "./ReportChapter";
import { SourceStudy } from "./SourceStudy";
import { api } from "@/lib/api";
import { useSession } from "./SessionProvider";

type Excerpt = { claim: string; quote: string; source: string; anchor: string };

type Comparison = { companies: string[]; features: { name: string; labels: string[] }[] };
type Action = Omit<Excerpt, "quote"> & { title: string; step: string };
type Preview = {
  comparison?: Comparison;
  excerpts: Excerpt[];
  sources: Record<string, number>;
  action?: Action;
  rivals?: { name: string; kind: "Direct" | "Indirect" }[];
};

export function ResearchOpening() {
  const { session } = useSession();
  const target = session?.config.sample ?? undefined;
  const [preview, setPreview] = useState<Preview>();
  useEffect(() => {
    setPreview(undefined);
    if (!target) return;
    let active = true;
    api<Preview>("/api/sample/excerpts?summary=true").then(data => {
      if (active) setPreview(data);
    }).catch(() => {});
    return () => { active = false; };
  }, [target]);
  useEffect(() => {
    const id = window.location.hash.slice(1);
    if (preview && ["report", "compare", "sample", "answers", "action-plan", "share", "how", "faq", "start"].includes(id)) {
      document.getElementById(id)?.scrollIntoView({ behavior: "instant" });
    }
  }, [preview]);
  const row = preview?.excerpts[0];
  const comparison = preview?.comparison;
  return <>
    <header className="ed-hero">
      <div className="hero-copy">
        <h1><span>Research a </span><em>company, product </em><em>or market.</em></h1>
        <p>Enter a name or website. Get a report on products, pricing, customer reviews and competitors, with links to the sources.</p>
        <HeroActions />
        <small>Free <span>·</span> Reports usually take <strong>15–25 minutes</strong></small>
      </div>
      <ReportCover target={target} preview={preview} />
    </header>

    <section id="report" className="report-tour" aria-labelledby="guide-title">
      <h2 id="guide-title">Inside your report</h2>
      <ReportChapter id="answers" number="01" title="Understand the business"
        description="Explore products, pricing and customer feedback. Ask follow-up questions and check the original passages behind the answers.">
        {row ? <Evidence row={row} /> :
          <blockquote className="open-question">“Where does the company explain its billing terms?”</blockquote>}
      </ReportChapter>
      <ReportChapter id="compare" number="02" title="Compare competitors"
        description="See who competes in a market, which features overlap and why buyers might choose one product over another.">
        <div id="sample">
          {comparison ? <ComparisonSheet {...comparison} rivals={preview.rivals} /> :
            <blockquote className="open-question">Which features come with the basic plan, and which cost extra?</blockquote>}
        </div>
      </ReportChapter>
      <ReportChapter id="action-plan" number="03" title="Decide what to do next"
        description="See which problems to tackle first. The action plan suggests where to start and how to measure progress.">
        <ActionExample action={preview?.action} />
      </ReportChapter>
      <ReportChapter id="share" number="04" title="Share the analysis"
        description="Download a PDF or PowerPoint, or create a public link. Your follow-up questions and meeting briefs stay private.">
        {target ? <SampleFiles target={target} /> : <p>Refresh your research later to see what changed since the last report.</p>}
      </ReportChapter>
    </section>
  </>;
}

// Shorten familiar display names only. Keep the full comparison in the linked report.
const shortNames = new Map([["Advanced Micro Devices", "AMD"], ["Intel Corporation", "Intel"],
  ["Google – Tensor Processing Units", "Google TPUs"]]);

function shortName(name: string) {
  return shortNames.get(name) ?? name;
}

function ReportCover({ target, preview }: { target?: string; preview?: Preview }) {
  const total = Object.values(preview?.sources ?? {}).reduce((sum, count) => sum + count, 0);
  const row = preview?.excerpts.find(e => e.claim.startsWith(target + " builds ")) ?? preview?.excerpts[0];
  const feedback = preview?.excerpts.find(e => e !== row && e.claim.startsWith("Customers value "));
  return <div className="report-cover">
    <figure className="cover-page">
      <figcaption>{target ? "Sample report" : "Company research"}</figcaption>
      <SourceStudy />
      <div className="cover-title">{target || "Your report"}</div>
      <div className="cover-finding">
        {row ? <>
          <span>Key finding</span>
          <blockquote>{row.claim}</blockquote>
          <a href={"/sample#" + row.anchor}>Source · {row.source} ↗</a>
        </> : <>
          <span>Research questions</span>
          <blockquote>What does the business sell? What do customers say about it?</blockquote>
        </>}
      </div>
      {feedback && <div className="cover-finding">
        <span>Customer feedback</span>
        <blockquote>{feedback.claim}</blockquote>
        <a href={"/sample#" + feedback.anchor}>Source · {feedback.source} ↗</a>
      </div>}
      <div className="cover-footer">
        {total > 0 && <span>{total} {total === 1 ? "source" : "sources"}</span>}
        {target ? <a href="/sample">Full report ↗</a> : <a href="#report">Inside the report ↓</a>}
      </div>
    </figure>
  </div>;
}

function Evidence({ row }: { row: Excerpt }) {
  const product = row.quote.match(/^["“]?([^.!?]{1,68}) is licensed on a per-([a-z0-9]+) basis[.]/i);
  return <div className="evidence-pair">
    <small>Example follow-up</small>
    <blockquote>“{product ? `How is ${product[1]} licensed?` : `What does ${row.source} confirm?`}”</blockquote>
    <p>{product ? <>The licence applies <mark>per {product[2]}</mark>.</> : <MatchedText text={row.claim} other={row.quote} />}</p>
    <figure>
      <figcaption><a href={"/sample#" + row.anchor}>Original passage · {row.source} ↗</a></figcaption>
      <blockquote><MatchedText text={row.quote} other={row.claim} /></blockquote>
    </figure>
  </div>;
}

function ActionExample({ action }: { action?: Action }) {
  return <figure className="action-example">
    <figcaption>Action plan {action ? <a href="/sample#recommendations">Full plan ↗</a> : <span>Illustrative example</span>}</figcaption>
    <dl>
      <div><dt>Finding</dt>
        <dd>{action ? <>{action.claim} <a href={"/sample#" + action.anchor}>{action.source} ↗</a></> :
          "Customers say they need help to finish setting up the product."}</dd>
      </div>
      <div><dt>Recommendation</dt><dd>{action?.title ?? "Simplify setup for new customers."}</dd></div>
      <div><dt>First step</dt><dd>{action?.step ?? "Review support requests to find the step that causes the most confusion."}</dd></div>
    </dl>
  </figure>;
}

const formats = [{ file: "report.pdf", label: "PDF report" }, { file: "report.pptx", label: "PowerPoint slides" }];

function SampleFiles({ target }: { target: string }) {
  const [available, setAvailable] = useState<string[]>([]);
  useEffect(() => {
    // Older published copies can have just the HTML report. Check headers
    // without making visitors download the PDF or slides on page load.
    const controller = new AbortController();
    setAvailable([]);
    for (const { file } of formats) {
      fetch("/sample/" + file, { method: "HEAD", signal: controller.signal, cache: "no-store" })
        .then(response => {
          if (response.ok && !controller.signal.aborted) setAvailable(files => [...files, file]);
        }).catch(() => {});
    }
    return () => controller.abort();
  }, [target]);
  return <div className="sample-files">
    <p>{target} <span>Sample report</span></p>
    <a href="/sample">Web report <span>Read ↗</span></a>
    {formats.map(({file, label}) => available.includes(file) &&
      <a key={file} href={"/sample/" + file} download>{label} <span>Download ↓</span></a>)}
  </div>;
}

function ComparisonSheet({ companies, features, rivals }: Comparison & { rivals?: Preview["rivals"] }) {
  const rows = features.map(({ name, labels }) => ({
    name, confirmed: companies.filter((_, i) => labels[i] === "Yes"),
  })).filter(row => row.confirmed.length > 0);
  return <div className="comparison-sheet">
    {rivals?.length ? <dl className="report-rivals">
      {(["Direct", "Indirect"] as const).map(kind => {
        const names = rivals.filter(r => r.kind === kind).map(r => shortName(r.name));
        return names.length ? <div key={kind}>
          <dt>{kind} {names.length === 1 ? "rival" : "rivals"}</dt><dd>{names.join(", ")}</dd>
        </div> : null;
      })}
    </dl> : null}
    <p>Sample comparison <a href="/sample#features">Full table ↗</a></p>
    {rows.length > 0 && <>
      <table>
        <caption className="sr-only">Confirmed capabilities from the sample report</caption>
        <thead><tr><th scope="col">Capability</th><th scope="col">Confirmed for</th></tr></thead>
        <tbody>{rows.map(({name, confirmed}) =>
          <tr key={name}><th scope="row">{name}</th><td>{confirmed.map(shortName).join(", ")}</td></tr>)}</tbody>
      </table>
      <footer>Only companies with supporting evidence are listed for each capability.</footer>
    </>}
  </div>;
}

// Prefer distinctive shared terms such as “per-GPU”. Preserve the original
// wording, including punctuation, even if no suitable match is available.
function MatchedText({ text, other }: { text: string; other: string }) {
  const words = (value: string) => value.match(/[\p{L}\d]+(?:-[\p{L}\d]+)*/gu) ?? [];
  const candidates = new Set(words(other));
  const shared = words(text).filter(w => w.length >= 5 && candidates.has(w))
    .sort((a,b) => Number(b.includes("-")) - Number(a.includes("-")) || b.length - a.length || a.localeCompare(b));
  if (!shared.length) return text;
  const word = shared[0];
  const start = text.indexOf(word);
  return <>{text.slice(0, start)}<mark>{word}</mark>{text.slice(start + word.length)}</>;
}
