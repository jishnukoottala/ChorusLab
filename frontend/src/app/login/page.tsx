import type { Metadata } from "next";
import { LoginForm } from "@/components/login-form";
import { buttonClass, ErrorMessage } from "@/components/ui";
import { AUTH_MODE } from "@/lib/config";

export const metadata: Metadata = { title: "Sign in" };

const ERRORS: Record<string, string> = {
  "not-invited": "That GitHub account is not on the invite list. Ask the owner to add your email or username.",
  expired: "The sign-in took too long or was interrupted. Please try again.",
  github: "GitHub did not complete the sign-in. Please try again.",
};

export default async function LoginPage({ searchParams }: { searchParams: Promise<{ error?: string }> }) {
  const { error } = await searchParams;
  const message = error ? ERRORS[error] : undefined;
  return (
    <main id="main" className="mx-auto flex min-h-screen max-w-md flex-col justify-center px-4">
      <div className="rounded-xl border border-line bg-surface/70 p-6">
        <h1 className="mb-1 text-2xl font-bold">Research Team</h1>
        <p className="mb-6 text-sm text-fg-muted">Sign in to start a verified, cited research run.</p>
        {AUTH_MODE === "github" ? (
          <div className="space-y-4">
            {message && <ErrorMessage>{message}</ErrorMessage>}
            {/* A plain link, not fetch: the browser must follow the redirect to GitHub. */}
            <a href="/api/auth/github" className={`${buttonClass()} w-full`}>
              Sign in with GitHub
            </a>
            <p className="text-xs text-fg-muted">Invite only. Your GitHub email or username must be on the list.</p>
          </div>
        ) : (
          <LoginForm />
        )}
      </div>
    </main>
  );
}
