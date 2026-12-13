"use client";

import { useEffect, useRef, useState } from "react";

/** Draw a continuous family of cubic curves. Nothing to download, and no loop offscreen. */
export function Current() {
  const canvas = useRef<HTMLCanvasElement>(null);
  const [paused, setPaused] = useState(false);
  const time = useRef(0);

  useEffect(() => {
    const node = canvas.current;
    const ctx = node?.getContext("2d");
    if (!node || !ctx) return;
    const ink = getComputedStyle(node).color;
    const reduce = matchMedia("(prefers-reduced-motion: reduce)");
    let frame = 0, last = 0, visible = false, w = 1, h = 1;
    const draw = () => {
      const t = time.current;
      const a = Math.sin(t), b = Math.cos(.77 * t);
      const count = w < 640 ? 76 : 134;
      ctx.clearRect(0, 0, w, h);
      ctx.strokeStyle = ink;
      ctx.lineWidth = w < 640 ? .68 : .8;
      for (let i = 0; i < count; i++) {
        const u = i / count;
        const v = Math.sin(u * Math.PI);
        const c = Math.cos(3.8 * u + t * .4);
        // The two halves share a tangent so no crease forms as the wave moves.
        const x = .49 + .035*a;
        const y = .72 - .2*u + .14*v;
        const slope = .7 - 1.17*u + .13*c;
        ctx.beginPath();
        ctx.moveTo(-.05*w, h*(.37 + u*.65 + .16*a));
        ctx.bezierCurveTo(w*(.17 + .12*u), h*(-.37 + 1.18*u + .12*b),
          w*(x - .16), h*(y + slope), w*x, h*y);
        ctx.bezierCurveTo(w*(x + .16), h*(y - slope),
          w*(.77 + .12*u), h*(-.38 + .9*v + .14*c),
          1.05*w, h*(.4 + .56*u + .18*b));
        ctx.globalAlpha = .64 + .2 * v;
        ctx.stroke();
      }
    };
    const tick = (now: number) => {
      if (now - last > 33) {
        time.current += Math.min(now - last, 66) * .00052;
        last = now;
        draw();
      }
      frame = requestAnimationFrame(tick);
    };
    const sync = () => {
      cancelAnimationFrame(frame);
      if (visible && !document.hidden && !reduce.matches && !paused) frame = requestAnimationFrame(tick);
    };
    const size = new ResizeObserver(() => {
      const dpr = Math.min(devicePixelRatio, 2);
      w = node.clientWidth;
      h = node.clientHeight;
      node.width = w * dpr;
      node.height = h * dpr;
      ctx.setTransform(dpr,0,0,dpr,0,0);
      draw();
    });
    const view = new IntersectionObserver(([entry]) => { visible = entry.isIntersecting; sync(); });
    size.observe(node);
    view.observe(node);
    document.addEventListener("visibilitychange", sync);
    reduce.addEventListener("change", sync);
    return () => {
      size.disconnect();
      view.disconnect();
      cancelAnimationFrame(frame);
      document.removeEventListener("visibilitychange", sync);
      reduce.removeEventListener("change", sync);
    };
  }, [paused]);

  return <div className="current">
    <canvas ref={canvas} aria-hidden="true" />
    <button type="button" aria-label={paused ? "Play animation" : "Pause animation"} onClick={() => setPaused(!paused)}>
      <svg aria-hidden="true" viewBox="0 0 16 16" width="14" height="14" fill="currentColor">
        <path d={paused ? "M4 2l10 6L4 14Z" : "M4 2h2.5v12H4Zm5.5 0H12v12H9.5Z"} />
      </svg>
    </button>
  </div>;
}
