import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = { title: "Genie — food that fits", description: "Your thoughtful food ordering companion." };
export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <html lang="en"><body>{children}</body></html>;
}
