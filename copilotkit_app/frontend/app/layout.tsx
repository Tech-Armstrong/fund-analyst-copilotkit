import type { Metadata } from "next";
import { Inter, Inter_Tight, JetBrains_Mono, Newsreader } from "next/font/google";
import "@copilotkit/react-ui/styles.css";
import "./globals.css";
import { Providers } from "@/components/Providers";
import { THEME_INIT_SCRIPT } from "@/lib/theme";

// Self-hosted at build time: no render-blocking request to Google before
// first paint, and the files are preloaded with the page.
const inter = Inter({ subsets: ["latin"], weight: ["400", "500", "600"], variable: "--nf-inter", display: "swap" });
const interTight = Inter_Tight({ subsets: ["latin"], variable: "--nf-inter-tight", display: "swap", preload: false });
const newsreader = Newsreader({
  subsets: ["latin"],
  style: ["normal", "italic"],
  axes: ["opsz"],
  variable: "--nf-newsreader",
  display: "swap",
});
const mono = JetBrains_Mono({ subsets: ["latin"], weight: ["400", "500", "600"], variable: "--nf-mono", display: "swap", preload: false });

export const metadata: Metadata = {
  title: "Fund Analyst — CopilotKit",
  description:
    "Mutual Fund Analysis Assistant (CopilotKit + AG-UI experiment, parallel to the Streamlit app)",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    // data-theme is set before paint by the script below, so React must not
    // complain that the server-rendered <html> lacks it.
    <html
      lang="en"
      suppressHydrationWarning
      className={`${inter.variable} ${interTight.variable} ${newsreader.variable} ${mono.variable}`}
    >
      <head>
        <script dangerouslySetInnerHTML={{ __html: THEME_INIT_SCRIPT }} />
      </head>
      <body>
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}
