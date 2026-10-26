import type { Metadata } from "next";
import { Lato } from "next/font/google";
import "./globals.css";

// The kit uses Lato at 300/400/700 (Light, Regular, Bold).
const lato = Lato({
  variable: "--font-lato",
  subsets: ["latin"],
  weight: ["300", "400", "700"],
});

export const metadata: Metadata = {
  title: "Call Tracker",
  description: "Sales team call activity",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" className={`${lato.variable} h-full antialiased`}>
      <body className="min-h-full">{children}</body>
    </html>
  );
}
