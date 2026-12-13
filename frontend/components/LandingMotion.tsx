"use client";

import { useEffect } from "react";

// Observe stable containers so asynchronously loaded sample content animates with its chapter.
// Without JavaScript, all text, links and form controls retain their final positions.
export function LandingMotion() {
  useEffect(() => {
    if (!("IntersectionObserver" in window)) return;
    const motion = matchMedia("(prefers-reduced-motion: no-preference)");
    const sections = document.querySelectorAll(
      ".ed .report-tour h2, .ed .report-chapter, .ed .ed-how, .ed .ed-faq, .ed .research-start",
    );
    const observer = new IntersectionObserver(entries => {
      for (const entry of entries) {
        if (!entry.isIntersecting) continue;
        observer.unobserve(entry.target);
        if (entry.boundingClientRect.top >= 0) entry.target.classList.add("in-view");
      }
    }, { rootMargin: "0px 0px -6% 0px" });
    function watch() {
      observer.disconnect();
      for (const section of sections) {
        if (motion.matches) observer.observe(section);
        else section.classList.remove("in-view");
      }
    }
    watch();
    motion.addEventListener("change", watch);
    return () => {
      motion.removeEventListener("change", watch);
      observer.disconnect();
    };
  }, []);
  return null;
}
