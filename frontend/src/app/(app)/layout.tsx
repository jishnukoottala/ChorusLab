import Link from "next/link";
import { redirect } from "next/navigation";
import type { ReactNode } from "react";
import { RoleProvider } from "@/components/role-context";
import { SessionWatcher } from "@/components/session-watcher";
import { SignOutButton } from "@/components/sign-out-button";
import { isSignedIn } from "@/lib/session";

/** Everything inside this route group needs a session; the real check is the backend's 401. */
export default async function AppLayout({ children }: { children: ReactNode }) {
  if (!(await isSignedIn())) redirect("/login");
  return (
    <RoleProvider>
      <SessionWatcher />
      <header className="sticky top-0 z-20 border-b border-line-subtle bg-canvas/90 backdrop-blur-sm">
        <div className="mx-auto flex h-14 max-w-[1200px] items-center justify-between px-4 sm:px-6">
          <Link href="/" className="flex items-center gap-2.5 font-display text-base font-medium tracking-tight">
            <span aria-hidden="true" className="size-2 rounded-full bg-accent" />
            Research Team
          </Link>
          <SignOutButton />
        </div>
      </header>
      <main id="main" className="mx-auto max-w-[1200px] px-4 py-6 sm:px-6 sm:py-8">
        {children}
      </main>
    </RoleProvider>
  );
}
