// A small, one-shot engraving on the sample's cover. The text is always readable.
export function SourceStudy() {
  return <svg className="source-study" viewBox="-206 -206 412 412" aria-hidden="true" fill="none">
    {[0, 1, 2].map(sector =>
      <g key={sector} transform={`rotate(${sector * 120})`} stroke="currentColor">
        {Array.from({length: 36}, (_, i) =>
          <path key={i} d="M0 -201 C0 -100 155 -148 84 0"
            transform={`rotate(${(i - 17.5) * 3.33})`} strokeWidth="1.9" />)}
      </g>)}
  </svg>;
}
