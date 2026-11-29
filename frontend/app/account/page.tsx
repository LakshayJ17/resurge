import type { Metadata } from "next";
import { AccountView } from "@/components/views/AccountView";

export const metadata: Metadata = { title: "Your account", robots: { index: false, follow: false } };

export default function Page() {
  return <AccountView />;
}
