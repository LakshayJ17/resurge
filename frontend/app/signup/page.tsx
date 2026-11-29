import type { Metadata } from "next";
import { AuthView } from "@/components/views/AuthView";

export const metadata: Metadata = {
  title: "Create a free account",
  description: "Create a free Resurge account and run AI competitor analyses with every fact linked to its source. "
    + "No card needed.",
  alternates: { canonical: "/signup" },
};

export default function Page() {
  return <AuthView mode="signup" />;
}
