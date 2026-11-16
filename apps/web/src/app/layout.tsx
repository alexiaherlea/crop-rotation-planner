import type { Metadata, Viewport } from "next";
import "leaflet/dist/leaflet.css";
import "./globals.css";
import "./analysis.css";
import "./tokens.css";
import "./design-system.css";
export const metadata: Metadata = {
  title: "CropPilot — crop planning",
  description:
    "Compare three plans for your next three main crops.",
};
export const viewport: Viewport = {
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#f4f5f0" },
    { media: "(prefers-color-scheme: dark)", color: "#0e1411" },
  ],
};
export default function Layout({ children }: { children: React.ReactNode }) {
  // Extensions such as Dark Reader add attributes to <html> before hydration.
  return (
    <html lang="en" suppressHydrationWarning>
      <body>{children}</body>
    </html>
  );
}
