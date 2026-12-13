
export type User = {
  email: string;
  is_admin: boolean;
  remaining: number | null; // null = no daily limit (admin)
  paused: boolean;
  admin_url: string | null; // from the server, so the dashboard's address isn't written into the public scripts
};

export type SiteConfig = {
  signup_open: boolean;
  discovery_limit: number;
  named_limit: number;
  /** the sign-up and log-in forms must send a solved proof-of-work puzzle (lib/pow.ts) */
  captcha?: boolean;
  runs_per_user_day: number;
  chat_per_user_day: number;
  private_mode: boolean;
  /** the company the public sample report (/sample) is about; null when the site has none */
  sample?: string | null;
};

export type Session = { user: User | null; config: SiteConfig };

/** unclear: several businesses go by the name typed; the person picks one from `choices` */
export type JobStatus = "queued" | "running" | "done" | "failed" | "unclear";

export type Choice = { name: string; website: string; description: string };

export type Job = {
  run_id: string;
  target: string;
  status: JobStatus;
  status_text: string;
  created_at: number;
  started_at: number | null;
  finished_at: number | null;
  error: string | null;
  choices: Choice[];
  report_url: string | null;
  step?: number; // running jobs: which of `steps` it is on
  steps?: number;
};

export type PhaseState = "pending" | "active" | "done" | "failed";

export type Phase = {
  title: string;
  state: PhaseState;
  started: number | null;
  ended: number | null;
  step: string; // what it is doing now, in words
  result: string; // what it produced, once done
  expected_s: number;
};

export type FeedEvent = { id: number; ts: number; agent: string; kind: string; tech: boolean; message: string };

export type AnalysisDetail = Job & {
  position: number;
  wait_minutes: number | null;
  now?: number; // server clock, to correct the viewer's
  typical?: string;
  slow_after_s?: number;
  progress?: { companies?: {name: string; pages: number; facts: number | null}[]; phases: Phase[]; counts: { pages: number; facts: number; ai_calls: number } };
  events: FeedEvent[];
  summary: { headline: string; summary: string; competitors: string[]; facts: number; quality: number } | null;
  files: { label: string; href: string }[];
  missing: boolean;
  ask_url?: string | null;
  pdf_url?: string | null;
  can_rate: boolean;
  feedback: Feedback | null;
  feedback_options: FeedbackOption[];
  tailored: string[]; // preferences taken from the person's earlier feedback
  share_url?: string | null; // the owner's share link, when it is on
  changes?: { since: number | null; items: string[] }; // a repeat: what moved since the person's last report
  brief_kinds?: BriefKind[]; // the meetings a brief can be written for (finished reports only)
};

export type BriefKind = { key: string; label: string; hint: string; ready: boolean };
type Cited = { cites: number[] };
export type Brief = {
  kind: string; label: string; target: string; opener: string;
  talking_points: ({ text: string } & Cited)[];
  numbers: ({ value: string; meaning: string } & Cited)[];
  questions: ({ question: string; answer: string } & Cited)[];
  ask: string[]; avoid: string[];
  sources: { n: number; claim: string; quote: string; url: string; domain: string }[];
};

export type Feedback = { rating: 1 | -1; reasons: string[]; comment: string };
export type FeedbackOption = { key: string; label: string; positive: boolean };

type Totals = { analyses: number; finished: number; failed: number; success_rate: number | null;
  avg_minutes: number | null; avg_quality: number | null; people: number };

export type Usage = {
  days: number;
  totals: Totals;
  previous: Totals; // the same numbers for the period just before
  daily: { day: string; finished: number; failed: number; quality: number | null }[];
  companies: { name: string; runs: number }[];
  failures: { reason: string; runs: number }[];
  feedback: {
    up: number; down: number;
    reasons: { label: string; positive: boolean; count: number }[];
    recent: { run_id: string; target: string; email: string; rating: 1 | -1; reasons: string[]; comment: string; ts: number }[];
  };
};

export type LiveJob = Job & { email: string; typical_s: number };

export type AdminData = {
  now: { running: LiveJob[]; queued: LiveJob[]; today: number; cap: number; users: number;
    backup_age_h: number | null; server_time: number };
  usage: Usage;
  jobs: (Job & { email: string; quality: number | null })[];
  users: { id: number; email: string; is_admin: boolean; created_at: number; last_login: number | null;
    failed_logins: number; disabled: boolean; locked: boolean; you: boolean;
    runs: number; failed: number; last_run: number | null }[];
  models: {
    providers: { name: string; active: boolean; requests_today: number; daily_limit: number | null;
      calls: number; failed: number; trains_on_data: boolean }[];
    models: { model: string; calls: number; failed: number; seconds: number | null; requests_today: number | null;
      daily_limit: number | null; last_error: string }[];
    disabled: { model: string; until: number; reason: string }[];
  };
  security: {
    events: { ts: number; event: string; email: string; ip: string; detail: string; problem: boolean }[];
    week: { event: string; count: number; problem: boolean }[];
  };
};
