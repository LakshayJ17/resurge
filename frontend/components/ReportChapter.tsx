import type { ReactNode } from "react";

export function ReportChapter({ id, number, title, description, children }: {
  id: string; number: string; title: string; description: string; children: ReactNode;
}) {
  return <article id={id} className="report-chapter">
    <header>
      <span aria-hidden="true">{number}</span>
      <h3>{title}</h3>
      <p>{description}</p>
    </header>
    <div>{children}</div>
  </article>;
}
