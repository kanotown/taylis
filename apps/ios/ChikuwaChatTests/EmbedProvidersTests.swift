import UIKit
import XCTest
@testable import ChikuwaChat

/// M223 (docs/WIKI.md §34.3-5): the outside embeds' table (apps/shared/embed-providers.json) — the generated
/// EmbedProvidersData is the JSON, and the matcher gives every case's provider and player URL.
final class EmbedProvidersTests: XCTestCase {
    private func fixture() throws -> JSONValue {
        let url = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
            .appendingPathComponent("shared/embed-providers.json")
        return try JSONDecoder().decode(JSONValue.self, from: Data(contentsOf: url))
    }

    private func strings(_ value: JSONValue?) -> [String] { value?.arrayValue?.compactMap(\.stringValue) ?? [] }

    private func number(_ value: JSONValue?) -> Int? {
        if case .number(let n)? = value { return Int(n) }
        return nil
    }

    func testEveryCase() throws {
        let cases = try XCTUnwrap(fixture()["cases"]?.arrayValue)
        XCTAssertEqual(cases.count, 47)
        for item in cases {
            let name = item["name"]?.stringValue ?? "?"
            let url = try XCTUnwrap(item["url"]?.stringValue)
            let found = EmbedProviders.match(url)
            XCTAssertEqual(found?.provider.id, item["provider"]?.stringValue, name)
            XCTAssertEqual(found?.src, item["embed"]?.stringValue, name)
        }
    }

    /// EmbedProvidersData (gen_embed_providers.py) holds what the JSON says: run the generator after editing the JSON.
    func testTheGeneratedTableIsTheJson() throws {
        let json = try fixture()
        XCTAssertEqual(EmbedProvidersData.referrerPolicy, json["referrer_policy"]?.stringValue)
        XCTAssertEqual(EmbedProvidersData.sandbox, json["sandbox"]?.stringValue)
        XCTAssertEqual(EmbedProvidersData.allow, json["allow"]?.stringValue)
        XCTAssertEqual(EmbedProvidersData.keepValue, json["keep_value"]?.stringValue)
        XCTAssertEqual(EmbedProvidersData.time, json["time"]?.stringValue)
        XCTAssertEqual(EmbedProvidersData.frameSrc, strings(json["frame_src"]))
        let providers = try XCTUnwrap(json["providers"]?.arrayValue)
        XCTAssertEqual(EmbedProvidersData.providers.map(\.id), providers.compactMap { $0["id"]?.stringValue })
        for (data, provider) in zip(EmbedProvidersData.providers, providers) {
            let id = data.id
            guard case .object(let names)? = provider["name"] else { return XCTFail("\(id): no names") }
            XCTAssertEqual(data.name, names.compactMapValues(\.stringValue), id)
            XCTAssertEqual(Set(data.name.keys), Set(AppLanguage.allCases.map(\.rawValue)), id)
            XCTAssertEqual(data.icon, provider["icon"]?.stringValue, id)
            let aspect = provider["aspect"]?.arrayValue ?? []
            XCTAssertEqual([data.aspectWidth, data.aspectHeight], aspect.compactMap(number), id)
            XCTAssertEqual(data.origins, strings(provider["origins"]), id)
            var needsReferrer = false
            if case .bool(let flag)? = provider["needs_referrer"] { needsReferrer = flag }
            XCTAssertEqual(data.needsReferrer, needsReferrer, id)
            XCTAssertEqual(data.start, strings(provider["start"]), id)
            let rules = provider["rules"]?.arrayValue ?? []
            XCTAssertEqual(data.rules.count, rules.count, id)
            for (rule, written) in zip(data.rules, rules) {
                XCTAssertEqual(rule.pattern, written["pattern"]?.stringValue, id)
                XCTAssertEqual(rule.embed, written["embed"]?.stringValue, id)
                XCTAssertEqual(rule.keep, strings(written["keep"]), id)
            }
        }
    }

    /// The pieces of the rule the cases lean on: the query (cut at `#`), the times, the names by UI language.
    func testTheRulesPieces() throws {
        XCTAssertEqual(EmbedProviders.queryPieces("https://a.example/x?a=1&b&c=2=3#d=4").map { "\($0.name)=\($0.value)" }, ["a=1", "c=2=3"])
        XCTAssertEqual(EmbedProviders.queryPieces("https://a.example/x#a=1?b=2").count, 0)
        XCTAssertEqual(EmbedProviders.seconds("90"), 90)
        XCTAssertEqual(EmbedProviders.seconds("90s"), 90)
        XCTAssertEqual(EmbedProviders.seconds("1m30s"), 90)
        XCTAssertEqual(EmbedProviders.seconds("1h2m3s"), 3723)
        XCTAssertEqual(EmbedProviders.seconds("1h"), 3600)
        XCTAssertEqual(EmbedProviders.seconds(""), 0)
        XCTAssertEqual(EmbedProviders.seconds("abc"), 0)
        XCTAssertEqual(EmbedProviders.seconds("90S"), 0) // matched as written
        let maps = try XCTUnwrap(EmbedProviders.provider("google_maps"))
        XCTAssertEqual(EmbedProviders.name(maps, language: .ja), "Google マップ")
        XCTAssertEqual(EmbedProviders.name(maps, language: .en), "Google Maps")
        XCTAssertEqual(EmbedProviders.name(maps, language: .zhHans), "Google 地图")
        XCTAssertNil(EmbedProviders.provider("example"))
        // Every kind of picture has its symbol.
        for provider in EmbedProvidersData.providers {
            XCTAssertNotEqual(EmbedProviders.symbol(provider.icon), "globe", provider.id)
            XCTAssertNotNil(UIImage(systemName: EmbedProviders.symbol(provider.icon)), provider.id)
        }
    }
}
