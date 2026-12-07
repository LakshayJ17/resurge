import type { Metadata } from "next";
import { AuthView } from "@/components/views/AuthView";

export const metadata: Metadata = {
  title: "Log in",
  description: "Log in to Resurge to start a competitor analysis or open your reports.",
  alternates: { canonical: "/login" },
};

export default function Page() {
  // light only, like the landing and sign-up pages (.light-only in globals.css)
  return <div className="light-only"><AuthView mode="login" /></div>;
}
