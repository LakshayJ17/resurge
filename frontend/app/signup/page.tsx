import type { Metadata } from "next";
import { AuthView } from "@/components/views/AuthView";

export const metadata: Metadata = {
  title: "Create a free account",
  description: "Create a free Resurge account and research any company and its competitors with AI, every fact linked to its source. "
    + "No card needed.",
  alternates: { canonical: "/signup" },
};

export default function Page() {
  // light only, like the landing page it is reached from (.light-only in globals.css)
  return <div className="light-only"><AuthView mode="signup" /></div>;
}
