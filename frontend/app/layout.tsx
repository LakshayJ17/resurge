import type { Metadata, Viewport } from "next";
import { SessionProvider } from "@/components/SessionProvider";
import { DESCRIPTION, SITE } from "@/lib/site";
import { SiteFooter } from "@/components/SiteFooter";
import { SiteHeader } from "@/components/SiteHeader";
import { THEME_SCRIPT } from "@/lib/theme";
import "@fontsource-variable/geist/index.css";
import "@fontsource-variable/newsreader/index.css";
import "@fontsource-variable/newsreader/wght-italic.css";
import "./globals.css";
import "./landing.css";

export const metadata: Metadata = {
  metadataBase: new URL(SITE),
  title: { default: "Company, product and market research | Resurge", template: "%s | Resurge" },
  description: DESCRIPTION,
  applicationName: "Resurge",
  openGraph: {
    type: "website",
    siteName: "Resurge",
    title: "Company, product and market research | Resurge",
    description: DESCRIPTION,
    images: [{ url: "/og.png", width: 1200, height: 630, alt: "Resurge: AI company and competitor research you can check" }],
  },
  twitter: { card: "summary_large_image", title: "Company, product and market research | Resurge",
    description: DESCRIPTION, images: ["/og.png"] },
  referrer: "same-origin",
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#f8f8f2" },
    { media: "(prefers-color-scheme: dark)", color: "#0d1d19" },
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
        <a className="skip" href="#top">Skip to content</a>
        <SessionProvider>
          <SiteHeader />
          <main id="top">{children}</main>
          <SiteFooter />
        </SessionProvider>
      </body>
    </html>
  );
}
