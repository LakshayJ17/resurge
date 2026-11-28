"use client";

import { useEffect, useState } from "react";

// Loaders on screen right now. A loader that replaces another one (the session check handing over to a page's own
// data) appears at once instead of fading in again.
let onScreen = 0;

/** Three dots and a short label while a page waits for the server. It fades in after a moment, so a fast answer
 * never flashes it; `screen` centres it in the page for a whole-page wait. */
export function Loading({ label = "Loading", screen = false }: { label?: string; screen?: boolean }) {
  const [instant] = useState(() => onScreen > 0);
  useEffect(() => {
    onScreen += 1;
    return () => {
      onScreen -= 1;
    };
  }, []);

  return (
    <p className={`loader${screen ? " screen" : ""}${instant ? " instant" : ""}`} role="status">
      <span className="loader-dots" aria-hidden="true"><i /><i /><i /></span>
      <span>{label}</span>
    </p>
  );
}
