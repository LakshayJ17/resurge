"use client";

import { useRouter } from "next/navigation";
import { useState, type FormEvent } from "react";
import { storeDraft, type Draft } from "@/lib/draft";
import { Arrow } from "./Logo";
import { useSession } from "./SessionProvider";

// These are editable questions, never presented as completed research.
const examples: Draft[] = [
  { company: "Swiggy", competitors: "", questions: "Which services does Swiggy offer beyond food delivery?" },
  { company: "Figma Slides", competitors: "", questions: "What do users like about Figma Slides, and where do they run into trouble?" },
  { company: "AI note-taking apps", competitors: "", questions: "Which apps offer free meeting transcription, and what are the limits?" },
];

export function ResearchStart() {
  const { session, loading } = useSession();
  const router = useRouter();
  const [company, setCompany] = useState("");
  const [error, setError] = useState("");
  const route = session?.user ? "/dashboard" : session?.config.signup_open === false ? "/login" : "/signup";

  function openDraft(draft: Draft) {
    try {
      storeDraft(draft);
    } catch {
      setError("Your browser couldn’t save a draft. Enter the company in your workspace instead.");
      return;
    }
    const next = "/dashboard?draft=1";
    router.push(session?.user ? next : route + "?next=" + encodeURIComponent(next));
  }

  function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (!company.trim()) {
      setError("Enter a company, product, market or website.");
      return;
    }
    openDraft({ company: company.trim(), competitors: "", questions: "" });
  }

  return <section id="start" className="research-start" aria-labelledby="start-title">
    <h2 id="start-title">Start your research</h2>
    <p>Enter a name or website. You can edit your draft {session?.user ? "in your workspace" : "after signing in"} before you run the research.</p>
    <form onSubmit={submit}>
      <label className="sr-only" htmlFor="draft-company">Company, product or market</label>
      <input id="draft-company" value={company} type="text" required maxLength={300}
        placeholder="Company, product or market" autoComplete="off" onChange={e => { setCompany(e.target.value); setError(""); }} />
      <button className="btn" type="submit" disabled={loading}>Create draft <Arrow /></button>
    </form>
    {error && <p role="alert">{error} <a href={route}>Continue without a draft</a></p>}
    <h3>Or start with a question</h3>
    <ul>
      {examples.map(example => <li key={example.company}>
        <button type="button" disabled={loading} onClick={() => openDraft(example)}>
          <strong>{example.company}</strong>
          <span>{example.questions}</span>
          <span>Use draft <Arrow /></span>
        </button>
      </li>)}
    </ul>
  </section>;
}
