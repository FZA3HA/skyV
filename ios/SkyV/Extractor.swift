import Foundation

struct Probe {
    var title: String? = nil
    var videoByHeight: [Int: URL] = [:]
    var audioURL: URL? = nil
    var isMusic: Bool = false
    var filename: String? = nil
    var mime: String? = nil
}

enum ProbeError: LocalizedError {
    case unsupportedLink, youtubeId, youtubeEmpty, noStream, spotifyMeta, spotifyNotFound, soundcloudUnsupported
    var errorDescription: String? {
        switch self {
        case .unsupportedLink: return "unsupported_link"
        case .youtubeId: return "youtube_id"
        case .youtubeEmpty: return "youtube_empty"
        case .noStream: return "youtube_no_stream"
        case .spotifyMeta: return "spotify_meta"
        case .spotifyNotFound: return "spotify_not_found"
        case .soundcloudUnsupported: return "soundcloud_unsupported"
        }
    }
}

/// Best-effort probing without yt-dlp (not available on iOS):
/// direct files, og:video/og:audio, YouTube Innertube unciphered formats,
/// Spotify oEmbed matched to a public YouTube source, SoundCloud resolve.
enum Extractor {

    static func isMusicURL(_ raw: String) -> Bool {
        let u = raw.lowercased()
        return ["spotify.", "soundcloud.com", "bandcamp.com", "deezer.com", "music.youtube.com", "/song", "/track"].contains { u.contains($0) }
    }

    static func probe(_ raw: String) async throws -> Probe {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let url = URL(string: trimmed), let host = url.host?.lowercased() else {
            throw ProbeError.unsupportedLink
        }
        if host.contains("spotify.") { return try await probeSpotify(trimmed) }
        if host.contains("youtube.") || host == "youtu.be" { return try await probeYouTube(trimmed) }
        if host.contains("soundcloud.") { return try await probeSoundCloud(trimmed) }
        return try await probeGeneric(trimmed)
    }

    static func probeList(_ raw: String) async throws -> [Probe] {
        let u = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        if u.contains("/playlist/") || u.contains("/album/") {
            let (_, html) = try await get(u)
            let ids = matches(#"/track/([A-Za-z0-9]{22})"#, in: html).map { $0[1] }
            let unique = Array(Set(ids)).sorted()
            if !unique.isEmpty {
                var out: [Probe] = []
                for id in unique.prefix(50) {
                    if let p = try? await probeSpotify("https://open.spotify.com/track/\(id)") { out.append(p) }
                }
                if !out.isEmpty { return out }
            }
        }
        return [try await probe(u)]
    }

    // MARK: - helpers

    static func matches(_ pattern: String, in text: String) -> [[String]] {
        guard let re = try? NSRegularExpression(pattern: pattern) else { return [] }
        let ns = text as NSString
        return re.matches(in: text, range: NSRange(location: 0, length: ns.length)).map { m in
            (0..<m.numberOfRanges).map { i in ns.substring(with: m.range(at: i)) }
        }
    }

    static func get(_ urlString: String, headers: [String: String] = [:]) async throws -> (Int, String) {
        var req = URLRequest(url: URL(string: urlString)!, timeoutInterval: 30)
        req.setValue("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0) AppleWebKit/605.1.15", forHTTPHeaderField: "User-Agent")
        headers.forEach { req.setValue($1, forHTTPHeaderField: $0) }
        let (data, resp) = try await URLSession.shared.data(for: req)
        let code = (resp as? HTTPURLResponse)?.httpStatusCode ?? 0
        return (code, String(decoding: data, as: UTF8.self))
    }

    static func head(_ urlString: String) async -> (code: Int, mime: String?, filename: String?) {
        guard let url = URL(string: urlString) else { return (0, nil, nil) }
        var req = URLRequest(url: url, timeoutInterval: 20)
        req.httpMethod = "HEAD"
        req.setValue("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0) AppleWebKit/605.1.15", forHTTPHeaderField: "User-Agent")
        if let (_, resp) = try? await URLSession.shared.data(for: req),
           let http = resp as? HTTPURLResponse {
            var name: String? = nil
            if let cd = http.value(forHTTPHeaderField: "Content-Disposition") {
                name = matches(#"filename\*?=(?:UTF-8''|")?([^";]+)"#, in: cd).first?[1]
            }
            if name == nil {
                let file = url.path.split(separator: "/").last.map(String.init)
                if let f = file, !f.isEmpty { name = f.removingPercentEncoding ?? f }
            }
            return (http.statusCode, http.mimeType, name)
        }
        return (0, nil, nil)
    }

    static func metaContent(_ html: String, _ props: String...) -> String? {
        for p in props {
            if let m = matches("<meta[^>]+property=[\"']\(p)[\"'][^>]+content=[\"']([^\"']+)[\"']", in: html).first { return m[1] }
            if let m = matches("<meta[^>]+content=[\"']([^\"']+)[\"'][^>]+property=[\"']\(p)[\"']", in: html).first { return m[1] }
        }
        return nil
    }

    // MARK: - direct / generic

    static func probeGeneric(_ urlString: String) async throws -> Probe {
        let h = await head(urlString)
        if (200..<300).contains(h.code), let mime = h.mime?.lowercased() {
            if mime.hasPrefix("audio/") {
                return Probe(audioURL: URL(string: urlString), isMusic: true, filename: h.filename, mime: mime)
            }
            if mime.hasPrefix("video/") || mime == "application/octet-stream" {
                return Probe(videoByHeight: [0: URL(string: urlString)!], filename: h.filename, mime: mime)
            }
        }
        let (_, html) = try await get(urlString)
        if let v = metaContent(html, "og:video", "twitter:player:stream") {
            return Probe(title: metaContent(html, "og:title"), videoByHeight: [0: URL(string: v)!])
        }
        if let a = metaContent(html, "og:audio") {
            return Probe(title: metaContent(html, "og:title"), audioURL: URL(string: a), isMusic: true)
        }
        throw ProbeError.unsupportedLink
    }

    // MARK: - YouTube

    static func youtubeID(_ raw: String) -> String? {
        guard let url = URL(string: raw) else { return nil }
        if let q = url.query {
            for kv in q.split(separator: "&") {
                let parts = kv.split(separator: "=", maxSplits: 1)
                if parts.count == 2 && parts[0] == "v" { return String(parts[1]) }
            }
        }
        let seg = url.path.split(separator: "/").map(String.init)
        if url.host?.lowercased() == "youtu.be", let f = seg.first { return f }
        if seg.count >= 2, ["shorts", "embed", "live"].contains(seg[0]) { return seg[1] }
        return nil
    }

    static func probeYouTube(_ raw: String) async throws -> Probe {
        guard let id = youtubeID(raw) else { throw ProbeError.youtubeId }
        let payload: [String: Any] = [
            "context": ["client": ["clientName": "ANDROID", "clientVersion": "19.08.35",
                                    "deviceMake": "Google", "deviceModel": "Pixel 6",
                                    "osName": "Android", "osVersion": "14"]],
            "videoId": id,
            "playbackContext": ["contentPlaybackContext": ["vis": 0]],
            "racyCheckOk": true, "contentCheckOk": true
        ]
        var req = URLRequest(url: URL(string: "https://www.youtube.com/youtubei/v1/player?key=AIzaSyAO_FJ2SlqU8Q4STEHLGCilw_Y9_11qcW8&prettyPrint=false")!)
        req.httpMethod = "POST"
        req.httpBody = try JSONSerialization.data(withJSONObject: payload)
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.setValue("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0) AppleWebKit/605.1.15", forHTTPHeaderField: "User-Agent")
        req.setValue("3", forHTTPHeaderField: "X-YouTube-Client-Name")
        req.setValue("19.08.35", forHTTPHeaderField: "X-YouTube-Client-Version")
        let (data, _) = try await URLSession.shared.data(for: req)
        if data.isEmpty { throw ProbeError.youtubeEmpty }
        guard let root = try JSONSerialization.jsonObject(with: data) as? [String: Any] else { throw ProbeError.youtubeEmpty }
        let details = root["videoDetails"] as? [String: Any]
        let title = details?["title"] as? String
        guard let streaming = root["streamingData"] as? [String: Any] else { throw ProbeError.noStream }
        var videos: [Int: URL] = [:]
        var audio: URL? = nil
        var bestBitrate = -1
        func scan(_ key: String) {
            guard let arr = streaming[key] as? [[String: Any]] else { return }
            for f in arr {
                guard let u = (f["url"] as? String), !u.isEmpty, let furl = URL(string: u) else { continue }
                let mime = ((f["mimeType"] as? String) ?? "").split(separator: ";").first.map(String.init) ?? ""
                if mime.hasPrefix("audio") {
                    let br = (f["bitrate"] as? Int) ?? 0
                    if mime.contains("mp4") {
                        if br > bestBitrate { bestBitrate = br; audio = furl }
                    } else if audio == nil { audio = furl; bestBitrate = br }
                } else if mime.hasPrefix("video"), let h = f["height"] as? Int, h > 0, mime.contains("mp4"), videos[h] == nil {
                    videos[h] = furl
                }
            }
        }
        scan("formats"); scan("adaptiveFormats")
        let isMusic = title.map { t in
            raw.contains("music.youtube") || !matches(#"(?i)(official audio|official music|audio only|lyrics? video|topic)"#, in: t).isEmpty
        } ?? false
        return Probe(title: title, videoByHeight: videos, audioURL: audio, isMusic: isMusic)
    }

    // MARK: - Spotify

    static func probeSpotify(_ raw: String) async throws -> Probe {
        let enc = raw.addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed) ?? raw
        let (_, body) = try await get("https://open.spotify.com/oembed?url=\(enc)")
        guard let data = body.data(using: .utf8),
              let meta = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let title = meta["title"] as? String, !title.isEmpty else { throw ProbeError.spotifyMeta }
        let author = (meta["author_name"] as? String) ?? ""
        let query = "\(author) \(title)".addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed) ?? ""
        let (_, html) = try await get("https://www.youtube.com/results?search_query=\(query)")
        guard let vid = matches(#""videoId":"([A-Za-z0-9_-]{11})""#, in: html).first?[1] else { throw ProbeError.spotifyNotFound }
        let p = try await probeYouTube("https://www.youtube.com/watch?v=\(vid)")
        guard let audio = p.audioURL else { throw ProbeError.spotifyNotFound }
        let fullTitle = author.isEmpty ? title : "\(author) - \(title)"
        return Probe(title: fullTitle, audioURL: audio, isMusic: true)
    }

    // MARK: - SoundCloud (best effort)

    static func probeSoundCloud(_ raw: String) async throws -> Probe {
        let (_, html) = try await get(raw)
        let title = metaContent(html, "og:title")
        if let clientId = matches(#"client_id\s*[:=]\s*"([A-Za-z0-9]{32})""#, in: html).first?[1] {
            let resolve = "https://api-v2.soundcloud.com/resolve?url=\(raw.addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed) ?? raw)&client_id=\(clientId)"
            if let (_, body) = try? await get(resolve), let data = body.data(using: .utf8),
               let track = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
               let media = track["media"] as? [String: Any],
               let transcodings = media["transcodings"] as? [[String: Any]] {
                for t in transcodings {
                    let format = t["format"] as? [String: Any]
                    if format?["protocol"] as? String == "progressive", let streamBase = t["url"] as? String {
                        if let (_, sbody) = try? await get("\(streamBase)&client_id=\(clientId)"),
                           let sdata = sbody.data(using: .utf8),
                           let obj = try? JSONSerialization.jsonObject(with: sdata) as? [String: Any],
                           let direct = obj["url"] as? String, let durl = URL(string: direct) {
                            return Probe(title: title ?? (track["title"] as? String), audioURL: durl, isMusic: true)
                        }
                    }
                }
            }
        }
        throw ProbeError.soundcloudUnsupported
    }
}

private extension HTTPURLResponse {
    var httpStatusCode: Int { statusCode }
}
