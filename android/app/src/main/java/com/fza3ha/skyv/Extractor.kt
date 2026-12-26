package com.fza3ha.skyv

import org.json.JSONObject
import java.io.BufferedReader
import java.io.InputStreamReader
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLEncoder

data class Probe(
    val title: String? = null,
    /** height -> direct media url (0 = best/native single format) */
    val videoByHeight: Map<Int, String> = emptyMap(),
    val audioUrl: String? = null,
    val isMusic: Boolean = false,
    val filename: String? = null,
    val mime: String? = null
)

class ProbeException(message: String) : Exception(message)

/**
 * Best-effort media probing without yt-dlp (not available on Android):
 *  - direct media files (HEAD + content-type)
 *  - YouTube via the public Innertube player endpoint (unciphered formats only)
 *  - Spotify via public oEmbed metadata, matched to a public YouTube source
 *  - generic pages via og:video / og:audio meta tags
 */
object Extractor {

    private const val UA = "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/124 Mobile Safari/537.36"

    fun isMusicUrl(raw: String): Boolean {
        val u = raw.lowercase()
        return listOf("spotify.", "soundcloud.com", "bandcamp.com", "deezer.com", "music.youtube.com", "/song", "/track").any { it in u }
    }

    fun probe(rawUrl: String): Probe {
        val urlObj = URL(rawUrl.trim())
        val host = urlObj.host.lowercase()
        return when {
            host.contains("spotify.") -> probeSpotify(rawUrl.trim())
            host.contains("youtube.") || host == "youtu.be" || host.contains("music.youtube.") -> probeYouTube(rawUrl.trim())
            host.contains("soundcloud.") -> probeSoundCloud(rawUrl.trim())
            else -> probeGeneric(rawUrl.trim())
        }
    }

    /** For Spotify playlists/albums returns one Probe per track (best effort). */
    fun probeList(rawUrl: String): List<Probe> {
        val u = rawUrl.trim()
        if (u.contains("/playlist/") || u.contains("/album/")) {
            val html = get(u).second
            val ids = Regex("""/track/([A-Za-z0-9]{22})""").findAll(html).map { it.groupValues[1] }.distinct().take(50).toList()
            if (ids.isNotEmpty()) {
                return ids.mapNotNull { id ->
                    try { probeSpotify("https://open.spotify.com/track/$id") } catch (_: Exception) { null }
                }
            }
        }
        return listOf(probe(u))
    }

    // ------------------------------------------------------------------ HTTP

    private fun get(url: String, extraHeaders: Map<String, String> = emptyMap()): Pair<Int, String> {
        val c = URL(url).openConnection() as HttpURLConnection
        c.instanceFollowRedirects = true
        c.connectTimeout = 20000; c.readTimeout = 30000
        c.setRequestProperty("User-Agent", UA)
        extraHeaders.forEach { (k, v) -> c.setRequestProperty(k, v) }
        val code = c.responseCode
        val stream = if (code in 200..299) c.inputStream else c.errorStream
        val body = stream?.use { BufferedReader(InputStreamReader(it, Charsets.UTF_8)).readText() } ?: ""
        c.disconnect()
        return code to body
    }

    private fun head(url: String): Triple<Int, String?, String?> {
        val c = URL(url).openConnection() as HttpURLConnection
        c.instanceFollowRedirects = true
        c.connectTimeout = 20000; c.readTimeout = 30000
        c.requestMethod = "HEAD"
        c.setRequestProperty("User-Agent", UA)
        val code = c.responseCode
        val ct = c.getHeaderField("Content-Type")
        val cd = c.getHeaderField("Content-Disposition")
        c.disconnect()
        return Triple(code, ct, cd)
    }

    private fun filenameFrom(url: String, disposition: String?): String? {
        disposition?.let {
            Regex("""filename\*?=(?:UTF-8''|")?([^";]+)""", RegexOption.IGNORE_CASE).find(it)?.let { m ->
                return try { java.net.URLDecoder.decode(m.groupValues[1], "UTF-8") } catch (_: Exception) { m.groupValues[1] }
            }
        }
        val file = URL(url).path.substringAfterLast('/')
        if (file.isNotBlank()) return try { java.net.URLDecoder.decode(file, "UTF-8") } catch (_: Exception) { file }
        return null
    }

    // ------------------------------------------------------------------ direct / generic

    private fun probeGeneric(url: String): Probe {
        try {
            val (code, ct, cd) = head(url)
            if (code in 200..299 && ct != null) {
                val mime = ct.substringBefore(';').trim().lowercase()
                val name = filenameFrom(url, cd)
                if (mime.startsWith("audio/")) return Probe(audioUrl = url, isMusic = true, filename = name, mime = mime)
                if (mime.startsWith("video/") || mime == "application/octet-stream") {
                    return Probe(videoByHeight = mapOf(0 to url), filename = name, mime = mime)
                }
            }
        } catch (_: Exception) { /* fall through to og tags */ }
        val (_, html) = get(url)
        metaContent(html, "og:video", "twitter:player:stream")?.let { v ->
            return Probe(videoByHeight = mapOf(0 to v), title = metaContent(html, "og:title"))
        }
        metaContent(html, "og:audio")?.let { a ->
            return Probe(audioUrl = a, isMusic = true, title = metaContent(html, "og:title"))
        }
        throw ProbeException("unsupported_link")
    }

    private fun metaContent(html: String, vararg props: String): String? {
        for (p in props) {
            Regex("""<meta[^>]+property=["']$p["'][^>]+content=["']([^"']+)["']""", RegexOption.IGNORE_CASE)
                .find(html)?.let { return it.groupValues[1] }
            Regex("""<meta[^>]+content=["']([^"']+)["'][^>]+property=["']$p["']""", RegexOption.IGNORE_CASE)
                .find(html)?.let { return it.groupValues[1] }
        }
        return null
    }

    // ------------------------------------------------------------------ YouTube (Innertube, unciphered formats)

    private fun youtubeId(url: String): String? {
        val u = URL(url)
        u.getQuery()?.let { q ->
            q.split('&').forEach { kv ->
                val parts = kv.split('=', limit = 2)
                if (parts.size == 2 && parts[0] == "v") return parts[1]
            }
        }
        val seg = u.path.split('/').filter { it.isNotBlank() }
        if (u.host == "youtu.be" && seg.isNotEmpty()) return seg[0]
        if (seg.size >= 2 && (seg[0] == "shorts" || seg[0] == "embed" || seg[0] == "live")) return seg[1]
        return null
    }

    private fun probeYouTube(url: String): Probe {
        val id = youtubeId(url) ?: throw ProbeException("youtube_id")
        val payload = """
        {"context":{"client":{"clientName":"ANDROID","clientVersion":"19.08.35","deviceMake":"Google","deviceModel":"Pixel 6","osName":"Android","osVersion":"14"}},"videoId":"$id","playbackContext":{"contentPlaybackContext":{"vis":0}},"racyCheckOk":true,"contentCheckOk":true}
        """.trimIndent()
        val c = URL("https://www.youtube.com/youtubei/v1/player?key=AIzaSyAO_FJ2SlqU8Q4STEHLGCilw_Y9_11qcW8&prettyPrint=false")
            .openConnection() as HttpURLConnection
        c.requestMethod = "POST"; c.doOutput = true
        c.connectTimeout = 20000; c.readTimeout = 30000
        c.setRequestProperty("Content-Type", "application/json")
        c.setRequestProperty("User-Agent", UA)
        c.setRequestProperty("X-YouTube-Client-Name", "3")
        c.setRequestProperty("X-YouTube-Client-Version", "19.08.35")
        c.outputStream.use { it.write(payload.toByteArray(Charsets.UTF_8)) }
        val code = c.responseCode
        val body = (if (code in 200..299) c.inputStream else c.errorStream)?.use {
            BufferedReader(InputStreamReader(it, Charsets.UTF_8)).readText()
        } ?: ""
        c.disconnect()
        if (body.isBlank()) throw ProbeException("youtube_empty")
        val root = JSONObject(body)
        val details = root.optJSONObject("videoDetails")
        val title = details?.optString("title")?.takeIf { it.isNotBlank() }
        val streaming = root.optJSONObject("streamingData") ?: throw ProbeException("youtube_no_stream")
        val videos = mutableMapOf<Int, String>()
        var audio: String? = null
        var bestAudioBitrate = -1
        fun scan(arrName: String, isAudioOnlyList: Boolean) {
            val arr = streaming.optJSONArray(arrName) ?: return
            for (i in 0 until arr.length()) {
                val f = arr.optJSONObject(i) ?: continue
                val direct = f.optString("url").takeIf { it.isNotBlank() } ?: continue
                val mime = f.optString("mimeType").substringBefore(';').trim()
                if (mime.startsWith("audio")) {
                    val br = f.optInt("bitrate", 0)
                    if (br > bestAudioBitrate && mime.contains("mp4")) { bestAudioBitrate = br; audio = direct }
                    else if (audio == null) { audio = direct; bestAudioBitrate = br }
                } else if (mime.startsWith("video") && f.has("height")) {
                    val h = f.optInt("height", 0)
                    if (h > 0 && mime.contains("mp4") && !videos.containsKey(h)) videos[h] = direct
                }
            }
        }
        scan("formats", false); scan("adaptiveFormats", true)
        val isMusic = title != null && (url.contains("music.youtube") ||
            Regex("(?i)(official audio|official music|audio only|lyrics? video|topic)").containsMatchIn(title))
        return Probe(title = title, videoByHeight = videos, audioUrl = audio, isMusic = isMusic)
    }

    // ------------------------------------------------------------------ Spotify

    private fun probeSpotify(url: String): Probe {
        val enc = URLEncoder.encode(url, "UTF-8")
        val (_, body) = get("https://open.spotify.com/oembed?url=$enc")
        val meta = try { JSONObject(body) } catch (_: Exception) { throw ProbeException("spotify_meta") }
        val title = meta.optString("title").takeIf { it.isNotBlank() } ?: "Spotify track"
        val author = meta.optString("author_name")
        val query = URLEncoder.encode("$author $title", "UTF-8")
        val (_, html) = get("https://www.youtube.com/results?search_query=$query")
        val vid = Regex(""""videoId":"([A-Za-z0-9_-]{11})"""").find(html)?.groupValues?.get(1)
            ?: throw ProbeException("spotify_not_found")
        val p = probeYouTube("https://www.youtube.com/watch?v=$vid")
        val audio = p.audioUrl ?: throw ProbeException("spotify_not_found")
        return Probe(title = if (author.isNotBlank()) "$author - $title" else title, audioUrl = audio, isMusic = true)
    }

    // ------------------------------------------------------------------ SoundCloud (best effort)

    private fun probeSoundCloud(url: String): Probe {
        val (_, html) = get(url)
        val title = metaContent(html, "og:title")
        // Try to find a client_id in page/scripts, then resolve the track stream.
        val clientId = Regex("""client_id\s*[:=]\s*"([A-Za-z0-9]{32})"""").find(html)?.groupValues?.get(1)
        if (clientId != null) {
            try {
                val resolve = "https://api-v2.soundcloud.com/resolve?url=${URLEncoder.encode(url, "UTF-8")}&client_id=$clientId"
                val (_, body) = get(resolve)
                val track = JSONObject(body)
                val media = track.optJSONObject("media")
                val transcodings = media?.optJSONArray("transcodings")
                if (transcodings != null) {
                    for (i in 0 until transcodings.length()) {
                        val t = transcodings.optJSONObject(i) ?: continue
                        val fmt = t.optJSONObject("format") ?: continue
                        if (fmt.optString("protocol") == "progressive") {
                            val streamUrl = t.optString("url")
                            val (_, sbody) = get("$streamUrl&client_id=$clientId")
                            val direct = JSONObject(sbody).optString("url").takeIf { it.isNotBlank() }
                            if (direct != null) return Probe(title = title ?: track.optString("title"), audioUrl = direct, isMusic = true)
                        }
                    }
                }
            } catch (_: Exception) { /* fall through */ }
        }
        throw ProbeException("soundcloud_unsupported")
    }
}
