import type { Metadata } from "next";
import { Lato } from "next/font/google";
import "./globals.css";
import ThemeProvider from "@/app/_components/ThemeProvider";

// The kit uses Lato at 300/400/700 (Light, Regular, Bold).
const lato = Lato({
  variable: "--font-lato",
  subsets: ["latin"],
  weight: ["300", "400", "700"],
});

export const metadata: Metadata = {
  title: "Dialync — Admin",
  description: "Dialync admin dashboard — sales team call activity",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" suppressHydrationWarning className={`${lato.variable} h-full antialiased`}>
      <body className="min-h-full">
        <ThemeProvider>{children}</ThemeProvider>
      </body>
    </html>
  );
}
