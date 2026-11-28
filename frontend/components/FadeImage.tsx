"use client";

import { useEffect, useRef, useState } from "react";

/** An image that stays out of sight until it has fully arrived and then fades in, so a slow connection never shows it
 * drawn strip by strip. Without scripts it is an ordinary image (`.fade-img` in globals.css only hides it when they run). */
export function FadeImage({ className = "", alt, ...props }: React.ImgHTMLAttributes<HTMLImageElement> & { alt: string }) {
  const ref = useRef<HTMLImageElement>(null);
  const [shown, setShown] = useState(false);
  useEffect(() => {
    const img = ref.current;
    if (img?.complete) setShown(true); // it arrived (or failed) before the page's script started
  }, []);
  return (
    <img ref={ref} alt={alt} {...props} className={`${className} fade-img${shown ? " shown" : ""}`.trim()}
      onLoad={() => setShown(true)} onError={() => setShown(true)} />
  );
}
