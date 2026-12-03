import { ExternalLink, KeyRound, ShieldCheck, Trash2 } from "lucide-react";
import { type FormEvent, useEffect, useState } from "react";

import { describeAiError, type KeyProvider, type ProviderKeyOut, type ProviderKeysOut } from "../api/ai";
import { intlLocale, type MessageKey, t } from "../i18n";
import { openExternalLink } from "../platform/external";
import type { AppController } from "../state/app";
import { Badge, Button, cn, Input, Modal } from "./primitives";

/**
 * M197 (docs/AI.md §16): 管理 → AI → 「API キー」. The administrator enters each outside service's key here instead of a
 * file on the server (as Mattermost's System Console does). The server keeps it encrypted and never sends it back: this
 * screen only ever sees its last 4 characters. A key in the server's file wins and cannot be changed here.
 */

export interface KeyService {
  value: KeyProvider;
  label: MessageKey;
  use: MessageKey;
  /** Where an administrator gets a key. */
  url: string;
  /** What a key of the service starts with (the server checks it loosely too). */
  placeholder: string;
  /** M213: the texts of a key that is not an AI key (the Notion sync's token, 管理 → ドキュメント). */
  texts?: { input: MessageKey; saved: MessageKey; deleteTitle: MessageKey; deleteNote: MessageKey; getKey: MessageKey };
}

export const KEY_SERVICES: readonly KeyService[] = [
  { value: "anthropic", label: "aiKeys.provider.anthropic", use: "aiKeys.use.ai", url: "https://console.anthropic.com/settings/keys", placeholder: "sk-ant-…" },
  { value: "openai", label: "aiKeys.provider.openai", use: "aiKeys.use.ai", url: "https://platform.openai.com/api-keys", placeholder: "sk-…" },
  { value: "openalex", label: "aiKeys.provider.openalex", use: "aiKeys.use.openalex", url: "https://help.openalex.org/how-to-use-the-api/rate-limits-and-authentication", placeholder: "" },
  { value: "ncbi", label: "aiKeys.provider.ncbi", use: "aiKeys.use.ncbi", url: "https://www.ncbi.nlm.nih.gov/account/settings/", placeholder: "" },
];

/** The id of the section, for the 「API キー未設定」 marks elsewhere in the tab to lead here. */
export const API_KEYS_SECTION_ID = "ai-api-keys";

/** Scroll to the section and put the cursor in the service's field (the marks of a bot without its provider's key). */
export function goToApiKey(provider: KeyProvider): void {
  const section = document.getElementById(API_KEYS_SECTION_ID);
  section?.scrollIntoView?.({ block: "start", behavior: "smooth" });
  const field = document.querySelector<HTMLInputElement>(`[data-key-input="${provider}"]`);
  if (field && !field.disabled) field.focus();
}

function when(iso: string): string {
  return new Date(iso).toLocaleString(intlLocale(), { year: "numeric", month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" });
}

/** The status line of a service's key (設定済み …abcd・サーバのファイル・未設定・読めない). */
export function keyStatusText(row: ProviderKeyOut): string {
  if (row.source === "admin") return t("aiKeys.status.admin", { hint: row.hint ?? "" });
  if (row.source === "file") return t("aiKeys.status.file");
  if (row.source === "unreadable") return t("aiKeys.status.unreadable");
  return t("aiKeys.status.none");
}

/** A check's failure code in words (unknown codes as they are). */
export function checkReason(code: string | null | undefined): string {
  if (!code) return t("aiKeys.reason.unknown");
  const known: Record<string, MessageKey> = {
    invalid_key: "aiKeys.reason.invalidKey",
    forbidden: "aiKeys.reason.forbidden",
    rate_limited: "aiKeys.reason.rateLimited",
    server_error: "aiKeys.reason.serverError",
    timeout: "aiKeys.reason.timeout",
    network: "aiKeys.reason.network",
  };
  const key = known[code];
  if (key) return t(key);
  const http = /^http_(\d{3})$/.exec(code);
  return http ? t("aiKeys.reason.http", { code: http[1]! }) : code;
}

/** The last check of the key in use, or null when it has not been checked. */
export function checkText(row: ProviderKeyOut): string | null {
  if (!row.last_checked_at || row.last_check_ok === null || row.last_check_ok === undefined) return null;
  const at = when(row.last_checked_at);
  return row.last_check_ok ? t("aiKeys.checkOk", { when: at }) : t("aiKeys.checkFailed", { reason: checkReason(row.last_check_error), when: at });
}

export function ApiKeysSection({ controller, onChanged }: { controller: AppController; onChanged: () => void }) {
  // null: not loaded, or an older server (404): the section is not shown.
  const [state, setState] = useState<ProviderKeysOut | null>(null);
  useEffect(() => {
    const api = controller.api;
    if (!api) return;
    let live = true;
    api.adminAiKeys().then(
      (out) => { if (live) setState(out && Array.isArray(out.providers) && out.providers.length > 0 ? out : null); },
      () => { if (live) setState(null); },
    );
    return () => { live = false; };
  }, [controller.api]);
  if (!state) return null;
  const replace = (row: ProviderKeyOut) => {
    setState((current) => (current ? { ...current, providers: current.providers.map((p) => (p.provider === row.provider ? row : p)) } : current));
  };
  return (
    <section id={API_KEYS_SECTION_ID} aria-label={t("aiKeys.title")} className="space-y-3 rounded-xl border border-line p-3">
      <div className="space-y-1">
        <h3 className="flex items-center gap-1.5 text-sm font-semibold"><KeyRound size={14} /> {t("aiKeys.title")}</h3>
        <p className="text-xs text-muted">{t("aiKeys.note")}</p>
        {!state.can_store && <p className="text-xs text-danger" role="note">{t("aiKeys.cannotStore")}</p>}
      </div>
      <ul className="divide-y divide-line">
        {KEY_SERVICES.map((service) => {
          const row = state.providers.find((p) => p.provider === service.value);
          return row ? <KeyRow key={service.value} controller={controller} service={service} row={row} canStore={state.can_store} onSaved={(saved) => { replace(saved); onChanged(); }} /> : null;
        })}
      </ul>
    </section>
  );
}

export function KeyRow({ controller, service, row, canStore, onSaved }: { controller: AppController; service: KeyService; row: ProviderKeyOut; canStore: boolean; onSaved: (row: ProviderKeyOut) => void }) {
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState<"save" | "delete" | "check" | null>(null);
  const [confirming, setConfirming] = useState(false);
  const name = t(service.label);
  const fileManaged = row.source === "file";
  const editable = canStore && !fileManaged;
  const run = async (what: "save" | "delete" | "check", call: () => Promise<ProviderKeyOut>): Promise<boolean> => {
    setBusy(what);
    try {
      onSaved(await call());
      return true;
    } catch (error) {
      controller.setError(describeAiError(error));
      return false;
    } finally {
      setBusy(null);
    }
  };
  const save = (event: FormEvent) => {
    event.preventDefault();
    const key = draft.trim();
    if (!key || !editable) return;
    void run("save", () => controller.api!.adminSetAiKey(service.value, key)).then((ok) => {
      if (!ok) return;
      setDraft("");
      controller.setNotice(service.texts ? t(service.texts.saved) : t("aiKeys.saved", { provider: name }));
    });
  };
  const checked = checkText(row);
  const setBy = row.set_by ? controller.store.users.get(row.set_by) : undefined;
  return (
    <li className="space-y-2 py-3 first:pt-1 last:pb-1" data-testid={`ai-key-${service.value}`}>
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-sm font-medium">{name}</span>
        <Badge tone={row.source === "admin" || row.source === "file" ? "accent" : row.source === "unreadable" ? "danger" : "neutral"} className="font-medium">
          {keyStatusText(row)}
        </Badge>
        {fileManaged && row.hint && <span className="text-xs text-muted tabular-nums">…{row.hint}</span>}
        <a href={service.url} target="_blank" rel="noreferrer noopener" className="ml-auto inline-flex items-center gap-1 text-xs text-accent hover:underline" onClick={(event) => openExternalLink(event, service.url)}>
          {t(service.texts?.getKey ?? "aiKeys.getKey")} <ExternalLink size={12} />
        </a>
      </div>
      <p className="text-xs text-muted">{t(service.use)}</p>
      <form className="flex flex-wrap items-center gap-2" onSubmit={save}>
        <Input
          type="password"
          value={draft}
          autoComplete="off"
          spellCheck={false}
          data-key-input={service.value}
          aria-label={service.texts ? t(service.texts.input) : t("aiKeys.input", { provider: name })}
          placeholder={editable ? (row.stored ? t("aiKeys.placeholder.replace") : `${t("aiKeys.placeholder.new")}${service.placeholder ? `（${service.placeholder}）` : ""}`) : ""}
          disabled={!editable || busy !== null}
          className="min-w-0 flex-1 font-mono"
          onChange={(event) => setDraft(event.target.value)}
        />
        <Button type="submit" size="sm" disabled={!editable || busy !== null || !draft.trim()}>{busy === "save" ? t("aiKeys.saving") : t("aiKeys.save")}</Button>
        <Button type="button" size="sm" variant="secondary" disabled={busy !== null || row.source === "none" || row.source === "unreadable"} onClick={() => void run("check", () => controller.api!.adminCheckAiKey(service.value))}>
          <ShieldCheck size={14} /> {busy === "check" ? t("aiKeys.checking") : t("aiKeys.check")}
        </Button>
        {row.stored && (
          <Button type="button" size="sm" variant="ghost" className="text-danger" disabled={busy !== null} onClick={() => setConfirming(true)}>
            <Trash2 size={14} /> {t("aiKeys.delete")}
          </Button>
        )}
      </form>
      {(checked || row.set_at) && (
        <div className="space-y-0.5 text-xs text-muted">
          {checked && <p className={cn(row.last_check_ok === false && "text-danger")} data-testid={`ai-key-check-${service.value}`}>{checked}</p>}
          {row.set_at && row.stored && <p>{setBy ? t("aiKeys.setBy", { name: setBy.display_name, when: when(row.set_at) }) : t("aiKeys.setAt", { when: when(row.set_at) })}</p>}
        </div>
      )}
      {confirming && (
        <Modal onClose={() => setConfirming(false)} title={service.texts ? t(service.texts.deleteTitle) : t("aiKeys.deleteTitle", { provider: name })} className="w-[420px]">
          <p className="mt-3 text-sm text-muted">{fileManaged ? t("aiKeys.deleteNoteFile") : t(service.texts?.deleteNote ?? "aiKeys.deleteNote")}</p>
          <div className="mt-4 flex justify-end gap-2">
            <Button variant="secondary" onClick={() => setConfirming(false)}>{t("common.cancel")}</Button>
            <Button variant="danger" disabled={busy !== null} onClick={() => void run("delete", () => controller.api!.adminDeleteAiKey(service.value)).then((ok) => { if (ok) setConfirming(false); })}>
              {t("common.deleteConfirm")}
            </Button>
          </div>
        </Modal>
      )}
    </li>
  );
}
