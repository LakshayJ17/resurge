import type { Metadata } from "next";
import { AnalysisView } from "@/components/views/AnalysisView";

export const metadata: Metadata = { title: "Analysis", robots: { index: false, follow: false } };

export default function Page() {
  return <AnalysisView />;
}
