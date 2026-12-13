const strokes = {
  eye: "M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12ZM15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0Z",
  eyeOff: "M3 3l18 18M10 5.2Q11 5 12 5c6.5 0 10 7 10 7s-1 2-3 3.9M6 6.8C3.4 8.8 2 12 2 12s3.5 7 10 7c1.9 0 3.6-.6 5-1.4M9.9 9.9a3 3 0 0 0 4.2 4.2",
  search: "M20 20l-5-5M17 10.5a6.5 6.5 0 1 1-13 0 6.5 6.5 0 1 1 13 0Z",
  report: "M5 3h9l5 5v13H5ZM14 3v6h5M9 13h6m-6 4h4",
  controls: "M3 7h4m4 0h10M3 17h10m4 0h4M11 7a2 2 0 1 1-4 0 2 2 0 1 1 4 0Zm6 10a2 2 0 1 1-4 0 2 2 0 1 1 4 0Z",
  workspace: "M3 3h7v7H3Zm11 0h7v7h-7ZM3 14h7v7H3Zm11 0h7v7h-7Z",
  admin: "M4 4v16h16M9 15v-5m5 5V4m5 11V8",
  open: "M6 18 18 6M7 6h11v11",
  exit: "M10 4H4v16h6m-1-8h12m-5-5 5 5-5 5",
  download: "M12 3v12m-5-5 5 5 5-5M4 16v5h16v-5",
  slides: "M3 4h18v13H3Zm9 13v4m-4 0h8M8 12V9m4 3V7m4 5v-2",
  chat: "M3 4h18v13H10l-6 4v-4H3ZM8 9h8m-8 4h5",
  back: "M20 12H4m6-6-6 6 6 6",
};

export function Icon({ name, size = 18 }: { name: keyof typeof strokes; size?: number }) {
  return (
    <svg aria-hidden="true" width={size} height={size} viewBox="0 0 24 24" fill="none"
      stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round">
      <path d={strokes[name]} />
    </svg>
  );
}
