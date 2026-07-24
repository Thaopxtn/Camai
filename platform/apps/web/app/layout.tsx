import type {Metadata} from "next";
import "./globals.css";
import {Providers} from "@/components/providers";
import {ConsoleShell} from "@/components/console-shell";

export const metadata: Metadata = {
  title: "CamAI Command Center",
  description: "Nền tảng giám sát AI và nhận diện biển số Việt Nam",
};

export default function RootLayout({children}: Readonly<{children: React.ReactNode}>) {
  return <html lang="vi" suppressHydrationWarning><body><Providers><ConsoleShell>{children}</ConsoleShell></Providers></body></html>;
}
