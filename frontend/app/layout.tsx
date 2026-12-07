import type { Metadata, Viewport } from "next";
import { SessionProvider } from "@/components/SessionProvider";
import { DESCRIPTION, SITE } from "@/lib/site";
import { SiteFooter } from "@/components/SiteFooter";
import { SiteHeader } from "@/components/SiteHeader";
import { THEME_SCRIPT } from "@/lib/theme";
import "./globals.css";

export const metadata: Metadata = {
  metadataBase: new URL(SITE),
  title: { default: "Resurge: free AI company and competitor research you can check", template: "%s | Resurge" },
  description: DESCRIPTION,
  applicationName: "Resurge",
  openGraph: {
    type: "website",
    siteName: "Resurge",
    title: "Resurge: free AI company and competitor research you can check",
    description: DESCRIPTION,
    images: [{ url: "/og.png", width: 1200, height: 630, alt: "Resurge: AI company and competitor research you can check" }],
  },
  twitter: { card: "summary_large_image", title: "Resurge: free AI company and competitor research you can check",
    description: DESCRIPTION, images: ["/og.png"] },
  referrer: "same-origin",
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#fbfaf7" },
    { media: "(prefers-color-scheme: dark)", color: "#151514" },
  ],
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" suppressHydrationWarning>
      <head>
        {/* applies a saved light/dark choice before the first paint */}
        <script dangerouslySetInnerHTML={{ __html: THEME_SCRIPT }} />
      </head>
      <body>
        <SessionProvider>
          <SiteHeader />
          <main id="top">{children}</main>
          <SiteFooter />
        </SessionProvider>
      </body>
    </html>
  );
}
