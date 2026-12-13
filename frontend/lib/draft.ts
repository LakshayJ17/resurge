// A draft stays in this tab as the visitor signs in. Never put research questions in URLs.
export type Draft = { company: string; competitors: string; questions: string };
const key = "resurge.brief";

export function storeDraft(draft: Draft) {
  sessionStorage.setItem(key, JSON.stringify(draft));
}

export function takeDraft(): Draft | null {
  try {
    const raw = sessionStorage.getItem(key);
    if (!raw) return null;
    sessionStorage.removeItem(key);
    const data = JSON.parse(raw);
    if (typeof data?.company !== "string" || typeof data.competitors !== "string" || typeof data.questions !== "string") return null;
    return { company: data.company.slice(0, 300), competitors: data.competitors.slice(0, 400), questions: data.questions.slice(0, 900) };
  } catch {
    return null;
  }
}
