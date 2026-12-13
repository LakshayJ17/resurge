import type { Metadata } from "next";
import { DashboardView } from "@/components/views/DashboardView";

export const metadata: Metadata = { title: "Research workspace", robots: { index: false, follow: false } };

export default function Page() {
  return <DashboardView />;
}
