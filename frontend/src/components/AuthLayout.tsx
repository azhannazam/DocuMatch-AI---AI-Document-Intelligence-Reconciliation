import type { ReactNode } from "react";
import { useDocumentTitle } from "../hooks/useDocumentTitle";
import { Brand } from "./Brand";

export function AuthLayout({ title, children }: { title: string; children: ReactNode }) {
  useDocumentTitle(title);
  return (
    <main className="mx-auto flex min-h-dvh w-full max-w-sm flex-col justify-center px-4 py-10">
      <Brand />
      <h1 className="mt-6 mb-5 pb-3 text-xl font-semibold ledger-rule">{title}</h1>
      {children}
    </main>
  );
}
