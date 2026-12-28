import type { Metadata, Viewport } from "next";
import "./globals.css";
import PWARegister from "@/components/PWARegister";

export const metadata: Metadata = {
  title: "Voyage — AI Travel Concierge",
  description: "Plan flights, hotels, transfers, car rentals and itineraries in one chat. Demo only.",
  manifest: "/manifest.json",
  icons: [{ rel: "icon", url: "/icon.svg" }],
};
export const viewport: Viewport = { width: "device-width", initialScale: 1, viewportFit: "cover", themeColor: "#0f766e" };
export default function RootLayout({ children }: { children: React.ReactNode }) {
  return <html lang="en"><body><PWARegister />{children}</body></html>;
}
