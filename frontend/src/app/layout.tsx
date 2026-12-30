import type { Metadata } from "next";
import type { ReactNode } from "react";
import "./globals.css";
import { AuthProvider } from "@/components/auth/AuthProvider";
import { ApplicationShell } from "@/components/layout/ApplicationShell";

export const metadata: Metadata = {
  title: "DataPilot AI — Evidence-Driven Data Investigation",
  description:
    "Investigate PostgreSQL databases and documents with traceable SQL, statistical analysis, and deterministic verification.",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body className="font-sans antialiased">
        <AuthProvider>
          <ApplicationShell>{children}</ApplicationShell>
        </AuthProvider>
      </body>
    </html>
  );
}
