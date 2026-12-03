import { Building2, Loader2 } from "lucide-react";

import { Button } from "./primitives";
import type { GoogleButtonText } from "./sso";
import { t } from "../i18n";

/**
 * The Google sign-in button of the login screen, the invite screen and 「ログイン方法」 (docs/SSO.md §6, SIGN_IN.md §9):
 * the "G" with 「Google で…」, a neutral building for an organisation's own login, and a second, smaller line when the
 * wording has one.
 */
export function GoogleButton({ text, busy = false, disabled = false, onClick, className }: {
  text: GoogleButtonText;
  busy?: boolean;
  disabled?: boolean;
  onClick: () => void;
  className?: string;
}) {
  return (
    <Button
      type="button"
      variant="secondary"
      className={[text.subtitle ? "h-auto min-h-9 w-full gap-2.5 whitespace-normal py-2" : "w-full", className].filter(Boolean).join(" ")}
      disabled={disabled || busy}
      onClick={onClick}
      aria-label={text.title}
    >
      {busy ? <Loader2 size={16} className="animate-spin" /> : text.mark === "organization" ? <Building2 size={18} className="shrink-0 text-muted" /> : <GoogleMark />}
      {text.subtitle ? (
        <span className="flex min-w-0 flex-col items-start text-left">
          <span className="break-all">{text.title}</span>
          <span className="text-xs font-normal text-muted">{text.subtitle}</span>
        </span>
      ) : (
        text.title
      )}
    </Button>
  );
}

/** The Tauri app while a claim is open in the system browser (the invite screen and 「ログイン方法」). */
export function ClaimWaiting({ onCancel }: { onCancel: () => void }) {
  return (
    <div role="status" className="space-y-2 rounded-lg border border-line px-3 py-3 text-center text-sm">
      <div className="flex items-center justify-center gap-2 font-medium"><GoogleMark /> {t("login.continueInBrowser")}</div>
      <p className="text-xs text-muted">{t("login.googleReturns")}</p>
      <Button type="button" size="sm" variant="secondary" onClick={onCancel}>{t("common.cancel")}</Button>
    </div>
  );
}

/** Google's "G" as its sign-in button guidelines show it. */
export function GoogleMark({ size = 16 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 48 48" aria-hidden="true" className="shrink-0">
      <path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z" />
      <path fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z" />
      <path fill="#FBBC05" d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z" />
      <path fill="#34A853" d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z" />
    </svg>
  );
}
