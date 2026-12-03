/**
 * 「ログイン方法」 (M215, docs/SIGN_IN.md §5.7, §5.8 and §9.3): the rules the settings and the administration share — what
 * counts as a usable method, what may not be taken away (the last one), whether this session may change them without
 * proving who it is again, and the words for a method.
 */
import { ApiError } from "../api/errors";
import type { IdentityOut, SignInMethodKind, SignInMethodsOut } from "../api/types";
import { t } from "../i18n";

export type ReauthMethod = "password" | "google" | "apple";

/** A real answer of GET /users/me/sign-in-methods (an older server has no such route; a test's stub answers anything). */
export function isSignInMethods(value: unknown): value is SignInMethodsOut {
  if (!value || typeof value !== "object") return false;
  const out = value as { password?: unknown; identities?: unknown };
  return !!out.password && typeof out.password === "object" && typeof (out.password as { set?: unknown }).set === "boolean" && Array.isArray(out.identities);
}

/** 「使えるログイン方法」 (§2): the password, and each external account this server signs in with now. */
export function usableCount(methods: SignInMethodsOut): number {
  return (methods.password.set ? 1 : 0) + methods.identities.filter((identity) => identity.usable).length;
}

/** The last usable method cannot be unlinked (409 last_sign_in_method); an unusable one always can. */
export function canUnlink(methods: SignInMethodsOut, identity: IdentityOut): boolean {
  return !identity.usable || usableCount(methods) > 1;
}

export function canRemovePassword(methods: SignInMethodsOut): boolean {
  return methods.password.set && usableCount(methods) > 1;
}

/** Whether this session may still link, unlink and set a password without proving who it is (the 10-minute window). */
export function reauthOpen(methods: SignInMethodsOut, now: number = Date.now()): boolean {
  if (!methods.reauth_until) return false;
  const until = Date.parse(methods.reauth_until);
  return Number.isFinite(until) && until > now;
}

/** The ways this account can prove who it is, as the server would name them (`reauth_required`'s details.methods). */
export function reauthMethods(methods: SignInMethodsOut): ReauthMethod[] {
  const found: ReauthMethod[] = methods.password.set ? ["password"] : [];
  for (const provider of ["google", "apple"] as const) {
    if (methods.identities.some((identity) => identity.provider === provider && identity.usable)) found.push(provider);
  }
  return found;
}

/** `403 reauth_required`'s `details.methods` (null for any other error). */
export function reauthRequired(error: unknown): ReauthMethod[] | null {
  if (!(error instanceof ApiError) || error.code !== "reauth_required") return null;
  const listed = (error.details as { methods?: unknown } | undefined)?.methods;
  const known = new Set<ReauthMethod>(["password", "google", "apple"]);
  return Array.isArray(listed) ? listed.filter((m): m is ReauthMethod => typeof m === "string" && known.has(m as ReauthMethod)) : [];
}

/**
 * Every usable method is an organisation's Google account: lost at graduation (§9.3's note, the rollover's reminder).
 */
export function organisationOnly(methods: SignInMethodsOut): boolean {
  if (methods.password.set) return false;
  const live = methods.identities.filter((identity) => identity.usable);
  return live.length > 0 && live.every((identity) => identity.provider === "google" && identity.kind === "organization");
}

/** 「Google」/「Apple」. */
export function providerName(provider: IdentityOut["provider"]): string {
  return provider === "apple" ? "Apple" : "Google";
}

/** The address a row shows: Apple's 「メールを非公開」 relay is 「非公開のアドレス」; none at all, 「アドレスなし」. */
export function identityAddress(identity: Pick<IdentityOut, "email" | "is_private_email">): string {
  if (identity.is_private_email) return t("signIn.privateAddress");
  return identity.email || t("signIn.noAddress");
}

/** 「Google（taro@gmail.com）」, as the invite screen and the confirmations say it. */
export function identityLabel(identity: Pick<IdentityOut, "provider" | "email" | "is_private_email">): string {
  return t("signIn.identity", { provider: providerName(identity.provider), address: identityAddress(identity) });
}

/** 「組織」/「個人」 (Apple is always personal: no badge). */
export function identityKindLabel(identity: Pick<IdentityOut, "provider" | "kind">): string | null {
  if (identity.provider !== "google") return null;
  return identity.kind === "organization" ? t("signIn.kind.organization") : t("signIn.kind.personal");
}

const SUMMARY_KEYS = {
  password: "signIn.summary.password",
  google_organization: "signIn.summary.googleOrganization",
  google_personal: "signIn.summary.googlePersonal",
  apple: "signIn.summary.apple",
} as const;

/** The administrators' list: 「パスワード・Google（組織）・Apple」 (empty for none). */
export function methodsSummary(kinds: readonly SignInMethodKind[]): string {
  return kinds.map((kind) => t(SUMMARY_KEYS[kind])).join(t("signIn.summary.separator"));
}
