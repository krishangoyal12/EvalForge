import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "EvalForge - RL Environment & Deterministic Eval Harness",
  description:
    "Observability dashboard for deterministic B2B RL environment snapshots, tool trajectories, and SQLite state verifiers.",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" className="dark">
      <body className="min-h-screen bg-[#090d16] text-slate-100 antialiased selection:bg-cyan-500/30">
        {children}
      </body>
    </html>
  );
}
