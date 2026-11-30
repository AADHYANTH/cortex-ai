import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Cortex AI — Knowledge intelligence",
  description:
    "Ingest approved sources, search them with hybrid retrieval, and ask questions answered with exact citations.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" suppressHydrationWarning>
      <body className="min-h-screen bg-canvas text-ink antialiased" suppressHydrationWarning>
        {children}
      </body>
    </html>
  );
}
