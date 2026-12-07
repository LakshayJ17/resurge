import type { Metadata } from "next";
import { FadeImage } from "@/components/FadeImage";
import { Flowchart } from "@/components/Flowchart";
import { HeroActions } from "@/components/HeroActions";
import { DESCRIPTION } from "@/lib/site";

export const metadata: Metadata = { alternates: { canonical: "/" } };

const GET = [
  { title: "An action plan", text: "Each move comes with a first step, an owner and a way to measure it." },
  { title: "Pricing side by side", text: "What a team of 10, 50 or 200 people would pay a year with each competitor." },
  { title: "A page per competitor", text: "Why buyers pick them, why they pick you, and how to win the deal." },
  { title: "Risks and battlecards", text: "The threats to watch, and a one-page sales card for each competitor." },
  { title: "Answers with sources", text: "Ask anything about the research; every answer cites the facts it came from." },
  { title: "Reports that learn from you",
    text: "Rate a report with a thumbs up or down. Your next ones get more of what you liked; the facts and checks stay the same." },
];

const USE = [
  { title: "Create a free account", text: "Sign up with your email and a password. Nothing to install, no card." },
  { title: "Type a company or its website",
    text: "For example Notion or linear.app. Optionally name the competitors you care about, add up to three "
      + "questions and pick how deep to go." },
  { title: "Watch it work", text: "The page shows each step as it happens. You can close it: the research keeps running." },
  { title: "Read and ask",
    text: "Open the report, download it as a PDF or slide deck, and ask follow-up questions." },
];

const PDF = [
  { title: "Starts with the company", text: "Who it is and what it sells, before any competitor." },
  { title: "Every chapter", text: "Summary, action plan, market, pricing, features, a chapter per competitor and the risks." },
  { title: "Easy to check", text: "Clickable contents and bookmarks; each citation jumps to the exact quote and its source." },
];

const INVESTORS = [
  { title: "Listings and live prices",
    text: "Each listed company's exchanges and tickers, such as NSE, BSE, Nasdaq or NYSE, linked to its live share price." },
  { title: "Official results",
    text: "Yearly revenue, profit and growth from official annual reports (the US SEC, and EU and UK filings), recent "
      + "quarters for US companies, the latest filings and insider trading reports. For other companies, Wikidata's "
      + "figures and the latest results the research found, with sources." },
  { title: "Facts, not tips",
    text: "Every figure has a date and a source. Resurge gives no buy, sell or hold advice and no price targets." },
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

const UNDER_THE_HOOD = [
  { title: "Polite, lawful crawling",
    text: "Follows robots.txt and each site's terms, waits between requests, and never logs in or gets around a block." },
  { title: "Guarded against prompt injection",
    text: "Your input and every web page are screened before any AI reads them; answers that leak instructions are replaced." },
  { title: "Free AI models with fallback",
    text: "Runs on the free tiers of several AI providers. When one model is busy, the next takes over." },
  { title: "Picks up where it stopped",
    text: "Progress is saved after every step, so a restart or crash never sends an analysis back to the start." },
];

export default function Landing() {
  return (
    <div className="wrap">
      <section className="hero">
        <div>
          <h1>AI competitor analysis you can check</h1>
          <p className="lede">
            Type a company or its website. Resurge&apos;s AI agents find its competitors, read their public pages,
            check every fact against its source and give you a report you can question.
          </p>
          <HeroActions />
          <p className="meta">Free to use. A quick analysis takes about 10 to 20 minutes.</p>
        </div>
        <figure className="preview">
          <FadeImage src="/report-preview.webp" width={1280} height={1000} fetchPriority="high"
            alt="A Resurge report: the action plan page with competitors, pricing and risks in the sidebar" />
          <figcaption>Every report opens on an action plan, with competitors, pricing and risks a click away.</figcaption>
        </figure>
      </section>

      <section aria-labelledby="what">
        <h2 id="what">What you get</h2>
        <div className="grid-3">
          {GET.map((g) => (
            <div className="item" key={g.title}><h3>{g.title}</h3><p>{g.text}</p></div>
          ))}
        </div>
        <p className="note" style={{ marginTop: 20 }}>
          Also as a PDF to share and a slide deck that opens in PowerPoint, Keynote and Google Slides.
        </p>
      </section>

      <section aria-labelledby="charts">
        <h2 id="charts">Charts that make the comparison clear</h2>
        <p className="lede measure" style={{ marginBottom: 28 }}>
          Features side by side, what each competitor costs as a team grows, a positioning map and a risk heatmap.
          Every price on a chart comes from a cited fact.
        </p>
        <div className="charts">
          <a className="preview" href="/chart-feature-matrix.webp" title="Open the chart full size">
            <FadeImage src="/chart-feature-matrix.webp" width={1200} height={892} loading="lazy"
              alt="Feature comparison: which features each competitor has, partly has, lacks or doesn't say" />
          </a>
          <a className="preview" href="/chart-cost-curve.webp" title="Open the chart full size">
            <FadeImage src="/chart-cost-curve.webp" width={1200} height={612} loading="lazy"
              alt="Annual cost by team size: the cheapest paid plan of each competitor for 1 to 200 seats" />
          </a>
        </div>
        <p className="note" style={{ marginTop: 12 }}>From a sample report; the companies and numbers are made up. Click a chart to see it full size.</p>
      </section>

      <section aria-labelledby="investors">
        <h2 id="investors">For investors who follow companies</h2>
        <p className="lede measure" style={{ marginBottom: 28 }}>
          When a company or its competitors are listed on a stock exchange, the report adds an investor page: where
          each one trades, its latest official results and filings, and how it compares with its rivals.
        </p>
        <div className="grid-3">
          {INVESTORS.map((x) => (
            <div className="item" key={x.title}><h3>{x.title}</h3><p>{x.text}</p></div>
          ))}
        </div>
      </section>

      <section aria-labelledby="pdf" className="pdf-feature">
        <div>
          <h2 id="pdf">Get the full report as a PDF</h2>
          <p className="lede">
            One document to read offline, print or send to your team, downloaded from the report page in one click.
          </p>
          <ul className="ticks">
            {PDF.map((p) => <li key={p.title}><strong>{p.title}.</strong> {p.text}</li>)}
          </ul>
        </div>
        <div className="pdf-pages">
          <FadeImage className="pg pg-3" src="/pdf-evidence.webp" width={600} height={849} loading="lazy"
            alt="Evidence appendix: each fact with its exact quote, source and confidence" />
          <FadeImage className="pg pg-2" src="/pdf-summary.webp" width={600} height={849} loading="lazy"
            alt="Executive summary page with key findings, threats and opportunities" />
          <FadeImage className="pg pg-1" src="/pdf-cover.webp" width={600} height={849} loading="lazy"
            alt="PDF cover with the headline and the number of competitors, facts and sources" />
        </div>
      </section>

      <section aria-labelledby="use">
        <h2 id="use">How to use it</h2>
        <ol className="steps">
          {USE.map((u) => (
            <li key={u.title}><div><h3>{u.title}</h3><p>{u.text}</p></div></li>
          ))}
        </ol>
      </section>

      <section aria-labelledby="how-title" id="how">
        <h2 id="how-title">How it works</h2>
        <p className="lede measure" style={{ marginBottom: 28 }}>
          Twenty-three AI agents, organised like a small research firm, run each analysis in stages. A fact reaches your
          report only if it was found on a public page and passed two checks.
        </p>
        <Flowchart />
        <div className="grid-4">
          {UNDER_THE_HOOD.map((u) => (
            <div className="item" key={u.title}><h3>{u.title}</h3><p>{u.text}</p></div>
          ))}
        </div>
      </section>

      <section aria-labelledby="faq">
        <h2 id="faq">Questions and answers</h2>
        <div className="faq">
          {FAQ.map((f) => (
            <div className="item" key={f.q}><h3>{f.q}</h3><p>{f.a}</p></div>
          ))}
        </div>
      </section>

      <script type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: JSON.stringify(JSON_LD).replace(/</g, "\\u003c") }} />

      <section className="cta">
        <h2>Try it on a company you know</h2>
        <HeroActions secondary={false} />
      </section>
    </div>
  );
}
