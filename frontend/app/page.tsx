import type { Metadata } from "next";
import { LandingMotion } from "@/components/LandingMotion";
import { ResearchWalkthrough } from "@/components/ResearchWalkthrough";
import { ResearchStart } from "@/components/ResearchStart";
import { ResearchOpening } from "@/components/ResearchExamples";

import { DESCRIPTION } from "@/lib/site";

export const metadata: Metadata = { alternates: { canonical: "/" } };

// Answers people (and AI assistants) look for, answer first. Shown on the page and repeated as structured data.
const FAQ = [
  { q: "Is Resurge free?",
    a: "Yes. No card is required. Your workspace shows how many analyses you have left today." },
  { q: "Can I update a report?",
    a: "Yes. Refresh the research from your workspace to see what changed since your last report." },
  { q: "Who can see my research?",
    a: "Reports are private unless you create a share link. AI providers receive your questions and company names, so leave out confidential details." },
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
      featureList: ["Company research", "Product research", "Market analysis", "Competitor discovery", "Pricing comparison", "Feature comparison", "Action plan",
        "Risk register", "Sales battlecards", "PDF and slide deck", "Chat with citations",
        "Investor page for listed companies", "Reports tailored to your ratings", "Meeting briefs",
        "Share by link", "Refresh with what changed"] },
    { "@type": "FAQPage", mainEntity: FAQ.map((f) => ({
      "@type": "Question", name: f.q, acceptedAnswer: { "@type": "Answer", text: f.a } })) },
  ],
};

export default function Landing() {
  return (
    <div className="ed light-only wrap">
      <LandingMotion />
      <ResearchOpening />
      <ResearchWalkthrough />

      <section aria-labelledby="faq" className="ed-faq">
        <h2 id="faq">Before you start</h2>
        <dl className="faq">
          {FAQ.map((f) => (
            <div key={f.q}><dt>{f.q}</dt><dd>{f.a}</dd></div>
          ))}
        </dl>
      </section>
      <ResearchStart />

      <script type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: JSON.stringify(JSON_LD).replace(/</g, "\\u003c") }} />

    </div>
  );
}
