import { redirect } from "next/navigation";
import { getOwnOauthSignup } from "../../../../lib/auth/oauth-signup-session";
import OauthSignupClient from "./OauthSignupClient";

function maskEmail(email: string): string {
  const [local, domain] = email.split("@");
  if (!domain) return "***";
  if (local.length <= 2) return `***@${domain}`;
  return `${local[0]}***${local[local.length - 1]}@${domain}`;
}

export default async function OauthSignupPage({
  searchParams,
}: {
  searchParams: Promise<{ token?: string }>;
}) {
  const { token } = await searchParams;
  if (!token) {
    redirect("/login?error=SignupSessionExpired");
  }

  // Null for a malformed or expired token, and for a link another browser started.
  const pending = await getOwnOauthSignup(token);
  if (!pending) {
    redirect("/login?error=SignupSessionExpired");
  }

  // The provider id travels as a string, not a component: it is resolved to a label and a
  // brand glyph on the client (`provider-registry` / `provider-brand`), which is what keeps
  // this server component's props serializable.
  return (
    <OauthSignupClient
      token={token}
      emailHint={maskEmail(pending.email)}
      provider={pending.provider}
    />
  );
}
