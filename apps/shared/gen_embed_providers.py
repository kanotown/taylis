#!/usr/bin/env python3
"""Generate the per-platform tables of the outside embeds from embed-providers.json (M223,
docs/WIKI.md §34.3-5). Run after editing the JSON:

    python3 apps/shared/gen_embed_providers.py

It first checks the JSON with a reference matcher (the rule its `_comment` states): every
case gives its provider and embed URL, every rule's embed URL starts with one of its provider's
origins and a `/`, and `frame_src` is the union of the origins in order. Then it writes the data
(no logic) for the three clients; each client matches with its own few lines and its tests run
the same cases:

- apps/desktop/src/ui/embedProvidersData.ts
- apps/ios/ChikuwaChat/UI/EmbedProvidersData.swift
- apps/android/app/src/main/java/jp/chikuwachat/android/ui/EmbedProvidersData.kt

and a plain copy of the JSON for the server (server/app/core/embed_providers.json: its image does not
contain apps/), which app/core/embeds.py reads so that the Notion sync's report no longer counts an
allowed embed as dropped. The server's tests (tests/test_embed_providers.py) check the copy, the
cases and the CSPs.
"""

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = json.loads((Path(__file__).parent / "embed-providers.json").read_text())
HEADER = "Generated from apps/shared/embed-providers.json by apps/shared/gen_embed_providers.py; do not edit by hand."
LOCALES = ("ja", "en", "zh-Hans")


def query_pieces(url: str) -> list[tuple[str, str]]:
    """The URL cut at its first `#`; the pieces `name=value` after the first `?` of the rest."""
    rest = url.split("#", 1)[0]
    if "?" not in rest:
        return []
    pieces = []
    for piece in rest.split("?", 1)[1].split("&"):
        name, eq, value = piece.partition("=")
        if eq:
            pieces.append((name, value))
    return pieces


def seconds(value: str) -> int:
    match = re.fullmatch(DATA["time"], value)
    if not match or not value:
        return 0
    h, m, s = (int(g) if g else 0 for g in match.groups())
    return h * 3600 + m * 60 + s


def embed_for(url: str) -> tuple[str, str] | None:
    """The reference matcher: (provider id, embed URL), or None for a plain bookmark."""
    for provider in DATA["providers"]:
        for rule in provider["rules"]:
            match = re.match(rule["pattern"], url, re.I)
            if not match:
                continue
            out = re.sub(r"\{(\d)\}", lambda g: match.group(int(g.group(1))) or "", rule["embed"])
            pieces = query_pieces(url)

            def add(name: str, value: str) -> str:
                return out + ("&" if "?" in out else "?") + f"{name}={value}"

            for name in rule.get("keep", []):
                found = next(
                    (v for n, v in pieces if n == name and re.match(DATA["keep_value"], v)), None
                )
                if found is not None:
                    out = add(name, found)
            starts = provider.get("start", [])
            start = next((seconds(v) for n, v in pieces if n in starts and seconds(v) > 0), 0)
            if start > 0:
                out = add("start", str(start))
            return provider["id"], out
    return None


def check() -> None:
    origins: list[str] = []
    for provider in DATA["providers"]:
        assert set(provider["name"]) == set(LOCALES), provider["id"]
        assert provider["icon"] in ("video", "map", "document", "slides", "sheet", "design")
        for origin in provider["origins"]:
            assert re.fullmatch(r"https://[a-z0-9.-]+", origin), origin
            if origin not in origins:
                origins.append(origin)
        for rule in provider["rules"]:
            assert rule["pattern"].startswith("^https?://") and rule["pattern"].endswith("$")
            re.compile(rule["pattern"])
            assert any(rule["embed"].startswith(o + "/") for o in provider["origins"]), rule
    assert DATA["frame_src"] == origins, (DATA["frame_src"], origins)
    for case in DATA["cases"]:
        got = embed_for(case["url"])
        want = (case["provider"], case["embed"]) if case["provider"] else None
        assert got == want, f"{case['name']}: {got} != {want}"


def q(text: str) -> str:
    return json.dumps(text, ensure_ascii=False)


def ts() -> str:
    lines = [
        f"// {HEADER}",
        "",
        'export type EmbedIcon = "video" | "map" | "document" | "slides" | "sheet" | "design";',
        "",
        "export interface EmbedRuleData {",
        "  pattern: string;",
        "  embed: string;",
        "  keep: readonly string[];",
        "}",
        "",
        "export interface EmbedProviderData {",
        "  id: string;",
        '  name: Readonly<Record<"ja" | "en" | "zh-Hans", string>>;',
        "  icon: EmbedIcon;",
        "  aspect: readonly [number, number];",
        "  origins: readonly string[];",
        "  needsReferrer: boolean;",
        "  start: readonly string[];",
        "  rules: readonly EmbedRuleData[];",
        "}",
        "",
        f"export const EMBED_REFERRER_POLICY = {q(DATA['referrer_policy'])};",
        f"export const EMBED_SANDBOX = {q(DATA['sandbox'])};",
        f"export const EMBED_ALLOW = {q(DATA['allow'])};",
        f"export const EMBED_KEEP_VALUE = {q(DATA['keep_value'])};",
        f"export const EMBED_TIME = {q(DATA['time'])};",
        "export const EMBED_FRAME_SRC: readonly string[] = [" + ", ".join(q(o) for o in DATA["frame_src"]) + "];",
        "",
        "export const EMBED_PROVIDERS: readonly EmbedProviderData[] = [",
    ]
    for p in DATA["providers"]:
        lines += [
            "  {",
            f"    id: {q(p['id'])},",
            "    name: { " + ", ".join(f"{q(loc)}: {q(p['name'][loc])}" for loc in LOCALES) + " },",
            f"    icon: {q(p['icon'])},",
            f"    aspect: [{p['aspect'][0]}, {p['aspect'][1]}],",
            "    origins: [" + ", ".join(q(o) for o in p["origins"]) + "],",
            f"    needsReferrer: {'true' if p.get('needs_referrer') else 'false'},",
            "    start: [" + ", ".join(q(s) for s in p.get("start", [])) + "],",
            "    rules: [",
        ]
        for r in p["rules"]:
            keep = "[" + ", ".join(q(k) for k in r.get("keep", [])) + "]"
            lines.append(f"      {{ pattern: {q(r['pattern'])}, embed: {q(r['embed'])}, keep: {keep} }},")
        lines += ["    ],", "  },"]
    lines += ["];", ""]
    return "\n".join(lines)


def swift() -> str:
    lines = [
        f"// {HEADER}",
        "",
        "struct EmbedRuleData {",
        "    let pattern: String",
        "    let embed: String",
        "    let keep: [String]",
        "}",
        "",
        "struct EmbedProviderData {",
        "    let id: String",
        '    /// Per UI language ("ja", "en", "zh-Hans").',
        "    let name: [String: String]",
        '    /// "video", "map", "document", "slides", "sheet" or "design".',
        "    let icon: String",
        "    let aspectWidth: Int",
        "    let aspectHeight: Int",
        "    let origins: [String]",
        "    let needsReferrer: Bool",
        "    let start: [String]",
        "    let rules: [EmbedRuleData]",
        "}",
        "",
        "enum EmbedProvidersData {",
        f"    static let referrerPolicy = {q(DATA['referrer_policy'])}",
        f"    static let sandbox = {q(DATA['sandbox'])}",
        f"    static let allow = {q(DATA['allow'])}",
        f"    static let keepValue = {q(DATA['keep_value'])}",
        f"    static let time = {q(DATA['time'])}",
        "    static let frameSrc: [String] = [" + ", ".join(q(o) for o in DATA["frame_src"]) + "]",
        "",
        "    static let providers: [EmbedProviderData] = [",
    ]
    for p in DATA["providers"]:
        lines += [
            "        EmbedProviderData(",
            f"            id: {q(p['id'])},",
            "            name: [" + ", ".join(f"{q(loc)}: {q(p['name'][loc])}" for loc in LOCALES) + "],",
            f"            icon: {q(p['icon'])},",
            f"            aspectWidth: {p['aspect'][0]},",
            f"            aspectHeight: {p['aspect'][1]},",
            "            origins: [" + ", ".join(q(o) for o in p["origins"]) + "],",
            f"            needsReferrer: {'true' if p.get('needs_referrer') else 'false'},",
            "            start: [" + ", ".join(q(s) for s in p.get("start", [])) + "],",
            "            rules: [",
        ]
        for r in p["rules"]:
            keep = "[" + ", ".join(q(k) for k in r.get("keep", [])) + "]"
            lines.append(f"                EmbedRuleData(pattern: {q(r['pattern'])}, embed: {q(r['embed'])}, keep: {keep}),")
        lines += ["            ]", "        ),"]
    lines += ["    ]", "}", ""]
    return "\n".join(lines)


def kq(text: str) -> str:
    """A Kotlin string literal: JSON's escapes, and `$` escaped (a template otherwise)."""
    return q(text).replace("$", "\\$")


def kotlin() -> str:
    lines = [
        "package jp.chikuwachat.android.ui",
        "",
        f"// {HEADER}",
        "",
        "data class EmbedRuleData(val pattern: String, val embed: String, val keep: List<String>)",
        "",
        "/** [name] per UI language (\"ja\", \"en\", \"zh-Hans\"); [icon] video, map, document, slides, sheet or design. */",
        "data class EmbedProviderData(",
        "    val id: String,",
        "    val name: Map<String, String>,",
        "    val icon: String,",
        "    val aspectWidth: Int,",
        "    val aspectHeight: Int,",
        "    val origins: List<String>,",
        "    val needsReferrer: Boolean,",
        "    val start: List<String>,",
        "    val rules: List<EmbedRuleData>,",
        ")",
        "",
        "object EmbedProvidersData {",
        f"    const val REFERRER_POLICY = {kq(DATA['referrer_policy'])}",
        f"    const val SANDBOX = {kq(DATA['sandbox'])}",
        f"    const val ALLOW = {kq(DATA['allow'])}",
        f"    const val KEEP_VALUE = {kq(DATA['keep_value'])}",
        f"    const val TIME = {kq(DATA['time'])}",
        "    val FRAME_SRC: List<String> = listOf(" + ", ".join(kq(o) for o in DATA["frame_src"]) + ")",
        "",
        "    val PROVIDERS: List<EmbedProviderData> = listOf(",
    ]
    for p in DATA["providers"]:
        lines += [
            "        EmbedProviderData(",
            f"            id = {kq(p['id'])},",
            "            name = mapOf(" + ", ".join(f"{kq(loc)} to {kq(p['name'][loc])}" for loc in LOCALES) + "),",
            f"            icon = {kq(p['icon'])},",
            f"            aspectWidth = {p['aspect'][0]},",
            f"            aspectHeight = {p['aspect'][1]},",
            "            origins = listOf(" + ", ".join(kq(o) for o in p["origins"]) + "),",
            f"            needsReferrer = {'true' if p.get('needs_referrer') else 'false'},",
            "            start = listOf(" + ", ".join(kq(s) for s in p.get("start", [])) + "),",
            "            rules = listOf(",
        ]
        for r in p["rules"]:
            keep = "listOf(" + ", ".join(kq(k) for k in r.get("keep", [])) + ")"
            lines.append(f"                EmbedRuleData({kq(r['pattern'])}, {kq(r['embed'])}, {keep}),")
        lines += ["            ),", "        ),"]
    lines += ["    )", "}", ""]
    return "\n".join(lines)


def server_copy() -> str:
    return json.dumps({"_comment": HEADER, **{k: v for k, v in DATA.items() if k != "_comment"}}, ensure_ascii=False, indent=1) + "\n"


def main() -> None:
    check()
    (ROOT / "server/app/core/embed_providers.json").write_text(server_copy())
    (ROOT / "apps/desktop/src/ui/embedProvidersData.ts").write_text(ts())
    (ROOT / "apps/ios/ChikuwaChat/UI/EmbedProvidersData.swift").write_text(swift())
    (ROOT / "apps/android/app/src/main/java/jp/chikuwachat/android/ui/EmbedProvidersData.kt").write_text(kotlin())
    print(f"checked {len(DATA['cases'])} cases; wrote {len(DATA['providers'])} providers to 3 platforms and the server")


if __name__ == "__main__":
    main()
