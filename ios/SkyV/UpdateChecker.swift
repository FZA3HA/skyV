import Foundation

/// Same generation logic as desktop/Android:
/// - prompt (non-blocking) the first time a newer asset is seen
/// - remember the declined generation (upd_seen, epoch seconds)
/// - if a NEWER asset arrives after that, downloads/conversions block
///   until the app is updated
final class UpdateChecker: ObservableObject {
    @Published var updateAvailable = false

    private(set) var latestVersion = ""
    private(set) var assetEpoch: TimeInterval = 0
    private(set) var releaseURL: String = ""
    @Published var blocked = false

    private let seenKey = "upd_seen"
    private var seen: TimeInterval {
        get { UserDefaults.standard.double(forKey: seenKey) }
        set { UserDefaults.standard.set(newValue, forKey: seenKey) }
    }

    var releasePageURL: URL? { URL(string: releaseURL) }

    func check() async {
        guard let url = URL(string: "https://api.github.com/repos/FZA3HA/skyV/releases/latest") else { return }
        var req = URLRequest(url: url, timeoutInterval: 15)
        req.setValue("skyV-ios-updater/1.0", forHTTPHeaderField: "User-Agent")
        guard let (data, resp) = try? await URLSession.shared.data(for: req),
              (resp as? HTTPURLResponse)?.statusCode == 200,
              let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else { return }
        let tag = (obj["tag_name"] as? String) ?? ""
        latestVersion = tag.replacingOccurrences(of: "skyV_v", with: "").replacingOccurrences(of: "v", with: "")
        releaseURL = (obj["html_url"] as? String) ?? ""
        var epoch: TimeInterval = 0
        if let assets = obj["assets"] as? [[String: Any]] {
            for a in assets where (a["name"] as? String)?.lowercased() == "skyv.ipa" {
                if let upd = a["updated_at"] as? String {
                    let fmt = DateFormatter()
                    fmt.locale = Locale(identifier: "en_US_POSIX")
                    fmt.timeZone = TimeZone(secondsFromGMT: 0)
                    fmt.dateFormat = "yyyy-MM-dd'T'HH:mm:ss'Z'"
                    epoch = fmt.date(from: upd)?.timeIntervalSince1970 ?? 0
                }
            }
        }
        assetEpoch = epoch
        let seenEpoch = seen
        let isNewerAsset = epoch > 0 && epoch != seenEpoch
        let isBlocked = epoch > seenEpoch && seenEpoch > 0
        await MainActor.run {
            self.blocked = isBlocked
            self.updateAvailable = isNewerAsset || self.versionIsNewer()
        }
    }

    private func versionIsNewer() -> Bool {
        guard !latestVersion.isEmpty else { return false }
        let cur = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "0.0.0"
        let a = latestVersion.split(separator: ".").map { Int($0) ?? 0 }
        let b = cur.split(separator: ".").map { Int($0) ?? 0 }
        for i in 0..<max(a.count, b.count) {
            let x = i < a.count ? a[i] : 0
            let y = i < b.count ? b[i] : 0
            if x != y { return x > y }
        }
        return false
    }

    /// Call when the user declines a non-blocking prompt.
    func markDeclined() {
        if assetEpoch > 0 { seen = assetEpoch }
    }
}
