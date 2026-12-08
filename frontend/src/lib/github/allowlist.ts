/**
 * Invite-only access: ALLOWED_GITHUB_EMAILS is a comma-separated list of email addresses and/or GitHub usernames.
 * An email entry matches any VERIFIED email on the GitHub account (private ones too, via the user:email scope).
 * An empty or missing list lets nobody in (fail closed).
 */
export function isAllowed(
  login: string,
  verifiedEmails: readonly string[],
  raw = process.env.ALLOWED_GITHUB_EMAILS,
): boolean {
  const entries = new Set(
    (raw ?? "")
      .split(",")
      .map((entry) => entry.trim().toLowerCase())
      .filter(Boolean),
  );
  if (entries.has(login.toLowerCase())) return true;
  return verifiedEmails.some((email) => entries.has(email.toLowerCase()));
}
