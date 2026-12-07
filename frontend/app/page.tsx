import type { Metadata } from "next";
import { FadeImage } from "@/components/FadeImage";
import { Flowchart } from "@/components/Flowchart";
import { HeroActions } from "@/components/HeroActions";
import { DESCRIPTION } from "@/lib/site";

export const metadata: Metadata = { alternates: { canonical: "/" } };

// Warm and editorial: the page reads like a printed research magazine. A dateline and a big serif headline, then
// numbered chapters, each a short paragraph with a margin note beside a numbered figure of real output (from
// `resurge demo`, whose companies and numbers are fictional).
type Chapter = { id: string; num: string; kicker: string; title: string; text: string; note: string; figure: React.ReactNode; caption: string };

/** The chat, set as an interview transcript (the demo's figures: Team plan $10 a user a month). */
function Transcript() {
  return (
    <div className="transcript">
      <p><span className="who">Q.</span> What would Atlas Docs cost a team of 50?</p>
      <p><span className="who">A.</span> About $6,000 a year on the Team plan, at $10 per user a month<sup>3</sup>. Single
        sign-on needs Enterprise, which is priced only through sales<sup>2</sup>.</p>
      <p className="src"><sup>3</sup> &ldquo;Team: $10 per user / month, billed annually&rdquo; &mdash; atlasdocs.example.com</p>
    </div>
  );
}

const CHAPTERS: Chapter[] = [
  { id: "compare", num: "I", kicker: "Compare", title: "Where you stand, at a glance",
    text: "What each competitor costs as your team grows, then a feature matrix that says unknown rather than "
      + "guess, a positioning map and a risk heatmap.",
    note: "Every price on a chart comes from a cited fact.",
    figure: <FadeImage className="plate" src="/chart-cost-curve.webp" width={1400} height={714} loading="lazy"
      alt="Annual cost by team size: the cheapest paid plan of each competitor for 1 to 200 seats" />,
    caption: "What each competitor costs a year as the team grows." },
  { id: "win", num: "II", kicker: "Win", title: "Walk into every deal prepared",
    text: "A battlecard for each competitor: why you win, where they are stronger and what to ask the buyer. Then an "
      + "action plan with a first step and an owner.",
    note: "Written for the people who sell.",
    figure: <FadeImage className="plate" src="/shot-battlecard.webp" width={1200} height={771} loading="lazy"
      alt="A battlecard: why we win, their strengths, their weaknesses and questions to ask the buyer" />,
    caption: "One competitor's battlecard." },
  { id: "proof", num: "III", kicker: "Proof", title: "Every fact shows its source",
    text: "Each claim keeps the exact sentence it came from. Code confirms the quote is on the page, then a second AI, "
      + "from a different company, checks the claim.",
    note: "Claims that fail never reach the report.",
    figure: <FadeImage className="plate" src="/shot-facts.webp" width={1200} height={832} loading="lazy"
      alt="The evidence list: each claim with its exact quote, its check, confidence and sources" />,
    caption: "The evidence list: claim, quote, check and source." },
  { id: "ask", num: "IV", kicker: "Ask", title: "Questions, answered from the research",
    text: "Every report comes with a chat that answers only from its checked facts, and says so when they don't "
      + "cover a question.",
    note: "Rate a report, and your next ones lean the way you like.",
    figure: <Transcript />,
    caption: "A question put to a sample report." },
  { id: "pdf", num: "V", kicker: "Share", title: "Take it with you",
    text: "The full report as a PDF with clickable contents and sources, and a slide deck for PowerPoint, Keynote or "
      + "Google Slides.",
    note: "It starts with your company, then a chapter per competitor.",
    figure: (
      <div className="pdf-pages">
        <FadeImage className="pg pg-3" src="/pdf-evidence.webp" width={600} height={849} loading="lazy"
          alt="Evidence appendix: each fact with its exact quote, source and confidence" />
        <FadeImage className="pg pg-2" src="/pdf-summary.webp" width={600} height={849} loading="lazy"
          alt="Executive summary page with key findings, threats and opportunities" />
        <FadeImage className="pg pg-1" src="/pdf-cover.webp" width={600} height={849} loading="lazy"
          alt="PDF cover with the headline and the number of competitors, facts and sources" />
      </div>
    ),
    caption: "Cover, summary and evidence pages of the PDF." },
];

const STEPS = [
  { title: "Type a company", text: "A name or a website. The competitors are found for you." },
  { title: "The agents get to work", text: "Twenty-three of them read public pages and check every fact. You can close the tab." },
  { title: "Read, download, ask", text: "A report, PDF, slides and a chat, in about 10 to 20 minutes." },
];

// Answers people (and AI assistants) look for, answer first. Shown on the page and repeated as structured data.
const FAQ = [
  { q: "What is Resurge?",
    a: "Resurge is a free web app for AI competitor analysis. You type a company or its website; AI agents find its "
      + "competitors, read their public pages, check every fact against its source and write a report with an action "
      + "plan, pricing and feature comparisons and the risks to watch." },
  { q: "Is Resurge free?",
    a: "Yes. It runs on the free tiers of AI and search services, so there is nothing to pay and no card to add. Each "
      + "account can run two analyses a day." },
  { q: "How long does an analysis take?",
    a: "A quick analysis compares 3 competitors and takes about 10 to 20 minutes. A standard one compares 4 and takes "
      + "about 25 to 40 minutes. You can close the page while it runs." },
  { q: "How does Resurge check its facts?",
    a: "Every fact must quote a public page word for word. Code checks that the quote really is on the page, then a "
      + "second AI model from a different company checks the claim. Facts that fail are left out, and each fact in "
      + "the report links to its quote and source." },
  { q: "What does a report include?",
    a: "A summary and action plan, pricing side by side, a feature comparison, a page per competitor, market trends, "
      + "risks and sales battlecards, as a website, a PDF and a slide deck, plus a chat that answers questions about "
      + "the research and cites its sources." },
  { q: "Can investors use Resurge?",
    a: "Yes. When a company or its competitors are listed on a stock exchange, the report adds an investor page: "
      + "where each one trades, with links to the live share price, yearly revenue and profit from official annual "
      + "reports in the US, EU and UK, and recent filings. It is factual only and is not investment advice." },
  { q: "Which companies can it research?",
    a: "Any company or product with a public website, in any country or industry. Resurge reads only public pages and "
      + "never logs in or gets around a paywall, so companies that publish little get shorter reports." },
  { q: "Is what I type private?",
    a: "Your reports are visible only to you, and you can delete your account and reports at any time. Company names "
      + "and questions are sent to free AI services to do the research, and these may keep what they receive, so "
      + "don't enter confidential information." },
];

// Structured data for search engines and AI assistants: what the app is, and the questions above. It describes the
// page it is on, so it needs no address: it must not contain the SITE stand-in, because React sends a long string
// like this one as a length-counted block that the server's address swap would break (tests/test_discovery.py).
const JSON_LD = {
  "@context": "https://schema.org",
  "@graph": [
    { "@type": "WebApplication", name: "Resurge", description: DESCRIPTION,
      applicationCategory: "BusinessApplication", operatingSystem: "Any (web browser)", isAccessibleForFree: true,
      offers: { "@type": "Offer", price: "0", priceCurrency: "USD" },
      featureList: ["Competitor discovery", "Pricing comparison", "Feature comparison", "Action plan",
        "Risk register", "Sales battlecards", "PDF and slide deck", "Chat with citations",
        "Investor page for listed companies", "Reports tailored to your ratings"] },
    { "@type": "FAQPage", mainEntity: FAQ.map((f) => ({
      "@type": "Question", name: f.q, acceptedAnswer: { "@type": "Answer", text: f.a } })) },
  ],
};

export default function Landing() {
  return (
    <div className="ed light-only wrap">
      <header className="ed-hero">
        <p className="dateline"><span>Competitor research</span><span>Free to use</span><span>Every fact cited</span></p>
        <h1>AI competitor analysis you can <em>check</em>.</h1>
        <div className="ed-intro">
          <p className="dropcap">Type a company. Resurge&apos;s agents find its competitors, read their public pages and
            write a report with pricing, features and a plan to win. Every fact in it links to the sentence it came
            from.</p>
          <HeroActions />
        </div>
        <figure className="ed-figure ed-lead">
          <FadeImage className="plate" src="/report-preview.webp" width={1280} height={1000} fetchPriority="high"
            alt="A Resurge report: the action plan page with competitors, pricing and risks in the sidebar" />
          <figcaption><b>Fig. 1</b> The opening page of a sample report. Its companies and numbers, like all on this
            page, are made up.</figcaption>
        </figure>
      </header>

      <ul className="ed-stats" aria-label="At a glance">
        <li><b>23</b>AI agents</li>
        <li><b>2</b>checks per fact</li>
        <li><b>$0</b>to run</li>
        <li><b>15 min</b>for a quick report</li>
      </ul>

      {CHAPTERS.map((c, i) => (
        <section key={c.id} aria-labelledby={c.id} className="chapter">
          <div className="margin">
            <p className="num" aria-hidden="true">{c.num}</p>
            <p className="kicker">{c.kicker}</p>
            <p className="note">{c.note}</p>
          </div>
          <div className="body">
            <h2 id={c.id}>{c.title}</h2>
            <p>{c.text}</p>
            <figure className="ed-figure">
              {c.figure}
              <figcaption><b>Fig. {i + 2}</b> {c.caption}</figcaption>
            </figure>
          </div>
          {c.id === "proof" && (
            <blockquote className="pull">
              <p>A fact reaches the report only if it was found on a public page and passed two checks.</p>
            </blockquote>
          )}
        </section>
      ))}

      <section aria-labelledby="how-title" id="how" className="ed-how">
        <h2 id="how-title">How it works</h2>
        <ol>
          {STEPS.map((s) => <li key={s.title}><h3>{s.title}</h3><p>{s.text}</p></li>)}
        </ol>
        <details className="more">
          <summary>Every stage of an analysis</summary>
          <Flowchart />
        </details>
      </section>

      <section aria-labelledby="faq" className="ed-faq">
        <h2 id="faq">Questions</h2>
        <div className="faq">
          {FAQ.map((f) => (
            <details key={f.q}><summary>{f.q}</summary><p>{f.a}</p></details>
          ))}
        </div>
      </section>

      <script type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: JSON.stringify(JSON_LD).replace(/</g, "\\u003c") }} />

      <section className="ed-end">
        <p className="fleuron" aria-hidden="true">&#x2766;</p>
        <h2>Try it on a company you know.</h2>
        <HeroActions secondary={false} />
      </section>
    </div>
  );
}
