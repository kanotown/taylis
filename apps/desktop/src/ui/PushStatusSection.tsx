import { BellRing } from "lucide-react";
import { useEffect, useState } from "react";

import type { PushStatusOut } from "../api/types";
import type { AppController } from "../state/app";
import { fullTimestamp } from "./format";
import { t } from "../i18n";

const ROUTE = { own: "pushStatus.own", relay: "pushStatus.relay", open_relay: "pushStatus.openRelay", off: "pushStatus.off" } as const;
const PROBLEM = {
  ended: "pushStatus.problem.ended",
  refused: "pushStatus.problem.refused",
  busy: "pushStatus.problem.busy",
  unreachable: "pushStatus.problem.unreachable",
} as const;

/**
 * Administration → 設定 → 「スマートフォンのプッシュ通知」 (docs/PUSH_RELAY.md §4.8): how this server reaches phones, and what the
 * open relay last said when it did not take a push. Reads only; the way is chosen in infra/.env. A server before it (404)
 * shows nothing.
 */
export function PushStatusSection({ controller }: { controller: AppController }) {
  const [status, setStatus] = useState<PushStatusOut | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let cancelled = false;
    const load = async () => {
      try {
        const row = await controller.api?.adminPushStatus();
        if (!cancelled && row) setStatus(row);
      } catch (error) {
        if (!cancelled && (error as { status?: number }).status !== 404) setFailed(true);
      }
    };
    void load();
    return () => { cancelled = true; };
  }, [controller.api]);
  if (!status && !failed) return null;
  // Only one platform's key is set: say which one gets nothing.
  const missing = status?.route === "own" && status.ios !== status.android ? (status.ios ? "Android" : "iOS") : null;
  return (
    <section aria-label={t("pushStatus.title")} className="flex items-start gap-3 rounded-xl border border-line px-3 py-2">
      <BellRing size={18} className="mt-0.5 shrink-0 text-muted" />
      <div className="min-w-0 flex-1 text-sm">
        <h3>{t("pushStatus.title")}</h3>
        {!status ? (
          <p className="text-xs text-muted">{t("pushStatus.failed")}</p>
        ) : (
          <div className="space-y-1 text-xs text-muted">
            <p>{t(ROUTE[status.route])}</p>
            {status.relay_url && <p className="break-all">{t("pushStatus.relayAddress", { url: status.relay_url })}</p>}
            {missing && <p>{t("pushStatus.missing", { platform: missing })}</p>}
            {status.route !== "off" && (
              <p>
                {t("pushStatus.phones", { count: status.phones_ready })}
                {status.phones_waiting > 0 && t("pushStatus.waiting", { count: status.phones_waiting })}
              </p>
            )}
            {status.last_sent_at && <p>{t("pushStatus.lastSent", { at: fullTimestamp(status.last_sent_at) })}</p>}
            {status.problem && (
              <p role="alert" className="text-danger">
                {t(PROBLEM[status.problem])}
                {status.problem_since && t("pushStatus.since", { at: fullTimestamp(status.problem_since) })}
              </p>
            )}
          </div>
        )}
      </div>
    </section>
  );
}
