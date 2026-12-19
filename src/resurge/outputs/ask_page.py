"""The "Ask the research" page: one standalone chat page (``ask.html``) next to the report.

It talks only to the same origin (``/api/runs/<run_id>/chat``), so it works when the hosted app serves the run;
opened as a file it explains how to open chat on the website.

Security: the target and suggested questions come from web pages via LLMs, so Jinja autoescaping is on, CSS is
inline, and the page carries a strict Content-Security-Policy; its one script is allowed by its SHA-256 hash.
"""

from __future__ import annotations

import base64
import hashlib
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined
from markupsafe import Markup

from resurge.schemas import ResearchReport

TEMPLATE_DIR = Path(__file__).parent / "templates"

PREVIOUS_ASK_HASH = b"sha256-Js41q8JclkOiVBIsjfSQJHbPdxZjjS3gMeLfuW9cYd4="

ASK_SCRIPT = r"""
(function () {
  var root = document.getElementById("ask");
  if (!root) return;
  var runId = root.getAttribute("data-run");
  var log = document.getElementById("ask-log");
  var form = document.getElementById("ask-form");
  var input = document.getElementById("ask-input");
  var status = document.getElementById("ask-status");
  var history = [];
  function el(tag, cls, text) { var e = document.createElement(tag); if (cls) e.className = cls; if (text) e.textContent = text; return e; }
  function safeHref(u) { try { var x = new URL(u); return (x.protocol === "https:" || x.protocol === "http:") ? x.href : null; } catch (e) { return null; } }
  function addMsg(role, text) { var m = el("div", "msg msg-" + role); m.appendChild(el("div", "msg-body", text)); log.appendChild(m); log.scrollTop = log.scrollHeight; return m; }
  function plainAnswer(text) {
    return text.replace(/^ {0,3}(?:`{3,}|~{3,}).*$/gm, "")
      .replace(/^ {0,3}#{1,6}[ \t]+(.+?)(?:[ \t]+#+)?[ \t]*$/gm, "$1")
      .replace(/^ {0,3}(?:-{3,}|\*{3,}|_{3,})[ \t]*$/gm, "")
      .replace(/^ {0,3}>[ \t]?/gm, "")
      .replace(/^([ \t]*)[-*+][ \t]+/gm, "$1")
      .replace(/\[([^\]\n]+)\]\(https?:\/\/[^)\n]+\)/g, "$1")
      .replace(/(`+)([^\n]+?)\1/g, "$2")
      .replace(/(\*{1,3}|~~)(?=\S)(.+?)(?<=\S)\1/g, "$2")
      .replace(/(?<!\w)(_{1,3})(?=\S)(.+?)(?<=\S)\1(?!\w)/g, "$2")
      .replace(/\n{3,}/g, "\n\n").trim();
  }
  function addCopyButton(meta, answer) {
    var button = el("button", "copy-answer", "⧉");
    button.type = "button";
    button.title = "Copy answer";
    button.setAttribute("aria-label", "Copy answer");
    var feedback = el("span", "copy-feedback");
    feedback.setAttribute("role", "status");
    button.addEventListener("click", async function () {
      var text = plainAnswer(answer);
      try {
        await navigator.clipboard.writeText(text);
        feedback.textContent = "Copied";
      } catch (error) {
        var field = el("textarea");
        field.setAttribute("aria-label", "Answer to copy");
        field.readOnly = true;
        field.value = text;
        meta.appendChild(field);
        field.select();
        try {
          if (!document.execCommand("copy")) throw new Error("Copy unavailable");
          feedback.textContent = "Copied";
        } catch (unavailable) {
          feedback.textContent = "Select and copy the text.";
          field.focus();
          field.select();
          field.addEventListener("blur", function () { field.remove(); }, { once: true });
          return;
        }
        field.remove();
        button.focus();
      }
    });
    meta.appendChild(button);
    meta.appendChild(feedback);
  }
  function addAnswer(data) {
    var m = addMsg("bot", data.answer || "No answer.");
    var meta = el("div", "msg-meta", "Confidence: " + (data.confidence || "low") + (data.grounded ? "" : " (not covered by the research)"));
    if (data.answer) addCopyButton(meta, data.answer);
    m.appendChild(meta);
    if (data.citations && data.citations.length) {
      var ol = el("ol", "msg-cites");
      data.citations.forEach(function (c) {
        var li = el("li"); li.value = c.n;
        li.appendChild(el("span", "", (c.competitor ? c.competitor + ": " : "") + (c.claim || "")));
        var href = c.url && safeHref(c.url);
        if (href) { var a = el("a", "", " " + (c.title || new URL(href).hostname)); a.href = href; a.target = "_blank"; a.rel = "noopener noreferrer nofollow"; a.referrerPolicy = "no-referrer"; li.appendChild(a); }
        ol.appendChild(li);
      });
      m.appendChild(ol);
    }
    var fu = (data.followups || []).slice(0, 3);
    if (fu.length) { var box = el("div", "suggest", "Follow-up questions"); fu.forEach(function (q) { var b = el("button", "", q); b.type = "button"; b.addEventListener("click", function () { ask(q); }); box.appendChild(b); }); m.appendChild(box); }
  }
  function ask(q) {
    q = (q || "").trim(); if (!q) return;
    if (location.protocol === "file:") { document.getElementById("ask-offline").scrollIntoView({ behavior: "smooth" }); return; }
    addMsg("user", q); input.value = ""; status.textContent = "Searching the research..."; form.querySelector("button").disabled = true;
    fetch("/api/runs/" + encodeURIComponent(runId) + "/chat", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ question: q, history: history.slice(-8) }) })
      .then(function (r) { return r.json().then(function (d) { if (!r.ok) throw new Error(d.detail || ("HTTP " + r.status)); return d; }); })
      .then(function (d) { addAnswer(d); history.push({ role: "user", content: q }, { role: "assistant", content: d.answer || "" }); status.textContent = ""; })
      .catch(function (e) { addMsg("bot", "Sorry - " + e.message); status.textContent = ""; })
      .finally(function () { form.querySelector("button").disabled = false; input.focus(); });
  }
  form.addEventListener("submit", function (ev) { ev.preventDefault(); ask(input.value); });
  Array.prototype.forEach.call(document.querySelectorAll("[data-suggest]"), function (b) { b.addEventListener("click", function () { ask(b.getAttribute("data-suggest")); }); });
  if (location.protocol === "file:") { status.textContent = ""; return; }
  fetch("/api/runs/" + encodeURIComponent(runId) + "/chat/status").then(function (r) { return r.ok ? r.json() : null; }).then(function (s) {
    if (!s) return;
    document.getElementById("ask-offline").hidden = true; form.hidden = false;
    status.textContent = s.indexed ? "" : "First question builds the search index - it can take a few seconds.";
  }).catch(function () {});
})();
""".strip()
ASK_HASH = "sha256-" + base64.b64encode(hashlib.sha256(ASK_SCRIPT.encode()).digest()).decode()
CSP = (f"default-src 'none'; img-src data:; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'; "
       f"script-src '{ASK_HASH}'; connect-src 'self'")


def suggested_questions(report: ResearchReport, comps: list[str]) -> list[str]:
    qs = []
    if comps:
        c = comps[0]
        qs += [f"How much would {c} cost for a team of 50?", f"What do customers complain about in {c}?"]
    if len(comps) > 1:
        qs.append(f"How do we win a deal against {comps[1]}?")
    if len(comps) > 2:
        qs.append(f"What has {comps[2]} launched recently?")
    if not comps:  # no competitors were found: the report is about the company alone
        t = report.brief.target
        return [f"What does {t} charge?", f"What do customers say about {t}?", "What should we do first, and why?",
                "What are the biggest risks?"]
    qs.append("Which competitor is the biggest threat, and why?")
    return qs[:5]


def build_ask(report: ResearchReport, path: Path) -> Path:
    """Write the chat page to ``path`` (usually ``<run>/ask.html``)."""
    env = Environment(loader=FileSystemLoader(str(TEMPLATE_DIR)), autoescape=True, undefined=StrictUndefined,
                      trim_blocks=True, lstrip_blocks=True)
    target = next((p.name for p in report.profiles if p.category == "target"), None) or report.brief.target
    comps = sorted((p for p in report.profiles if p.category != "target"), key=lambda p: -(p.threat_level or 0))
    html = env.get_template("ask.html.j2").render(
        report=report, target=target, suggestions=suggested_questions(report, [p.name for p in comps]),
        csp=Markup(CSP), script=Markup(ASK_SCRIPT))
    path = Path(path)
    path.write_text(html, encoding="utf-8")
    return path


__all__ = ["ASK_HASH", "ASK_SCRIPT", "build_ask", "suggested_questions"]
