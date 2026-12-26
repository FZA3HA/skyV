import SwiftUI
import UniformTypeIdentifiers
import UIKit

struct ContentView: View {
    @AppStorage("lang") private var lang: String = "ar"
    @AppStorage("theme_mode") private var themeMode: String = "dark"
    @AppStorage("open_after") private var openAfter: Bool = false

    @StateObject private var manager = DownloadManager.shared
    @StateObject private var updater = UpdateChecker()

    @State private var urlText: String = ""
    @State private var mode: TaskKind = .video
    @State private var qualities: [Int] = [0]
    @State private var selectedQuality: Int = 0
    @State private var localFile: URL? = nil
    @State private var localName: String = ""
    @State private var msg: String = ""
    @State private var msgIsError = false
    @State private var showImporter = false
    @State private var probeTask: Task<Void, Never>? = nil
    @State private var lastProbe: Probe? = nil
    @State private var lastProbeURL: String = ""
    @State private var showUpdateAlert = false
    @State private var shareURL: URL? = nil

    private var pal: Palette { Palette.of(themeMode) }
    private var isAr: Bool { lang == "ar" }
    private func s(_ ar: String, _ en: String) -> String { isAr ? ar : en }

    var body: some View {
        ZStack {
            pal.bg.opacity(0.85).ignoresSafeArea()
            VStack(spacing: 0) {
                header
                ScrollView {
                    VStack(alignment: .leading, spacing: 14) {
                        formCard
                        queueHeader
                        taskList
                        tips
                    }
                    .padding(.horizontal, 16)
                    .padding(.bottom, 16)
                }
                footer
            }
        }
        .environment(\.layoutDirection, isAr ? .rightToLeft : .leftToRight)
        .tint(pal.accent)
        .onAppear {
            manager.onDone = { task in
                if openAfter, let out = task.outputURL { shareURL = out }
            }
            Task { await updater.check() }
        }
        .fileImporter(isPresented: $showImporter, allowedContentTypes: [.movie]) { result in
            if case .success(let url) = result {
                let tmp = FileManager.default.temporaryDirectory.appendingPathComponent(url.lastPathComponent)
                try? FileManager.default.removeItem(at: tmp)
                if (try? FileManager.default.copyItem(at: url, to: tmp)) != nil {
                    localFile = tmp
                    localName = url.lastPathComponent
                    setMsg(s("تم اختيار الملف", "File selected"), error: false)
                }
            }
        }
        .alert(s("تحديث skyV", "skyV update"), isPresented: $showUpdateAlert) {
            Button(s("تنزيل وتثبيت", "Download & install")) {
                if !updater.blocked { updater.markDeclined() }
                if let u = updater.releasePageURL { UIApplication.shared.open(u) }
            }
            Button(s("لاحقًا", "Later"), role: .cancel) {
                if !updater.blocked { updater.markDeclined() }
            }
        } message: {
            Text(updater.blocked
                 ? s("يوجد تحديث أحدث على الجهاز. التحميل والتحويل متوقفان حتى تحديث التطبيق.\nهل تريد التحديث الآن؟",
                     "A newer update is available. Downloads and conversions are paused until you update the app.\nUpdate now?")
                 : s("يوجد تحديث جديد متاح.\nهل تريد تنزيله وتثبيته الآن؟", "A new update is available.\nDownload and install it now?"))
        }
        .sheet(item: Binding<IdentifiableURL?>(
            get: { shareURL.map(IdentifiableURL.init) },
            set: { shareURL = $0?.url }
        )) { item in
            ShareSheet(url: item.url)
        }
    }

    // MARK: - header / footer

    private var header: some View {
        HStack(spacing: 10) {
            Image("Logo")
                .resizable()
                .scaledToFit()
                .frame(width: 42, height: 42)
            VStack(alignment: isAr ? .trailing : .leading, spacing: 1) {
                Text("skyV").font(.system(size: 24, weight: .bold)).foregroundColor(pal.text)
                Text(s("تحميل وتحويل الوسائط — باحترافية", "Media downloader & converter"))
                    .font(.system(size: 12)).foregroundColor(pal.muted).lineLimit(1)
            }
            Spacer()
            if updater.updateAvailable {
                Button(action: { showUpdateAlert = true }) {
                    Text("⬇").font(.system(size: 16, weight: .bold)).foregroundColor(pal.onAccent)
                        .frame(width: 42, height: 40)
                        .background(Capsule().fill(pal.accent))
                }
            }
            Button(isAr ? "EN" : "عربي") {
                lang = isAr ? "en" : "ar"
            }
            .font(.system(size: 13, weight: .bold)).foregroundColor(pal.text)
            .padding(.horizontal, 14).padding(.vertical, 8)
            .background(Capsule().fill(pal.btn))
            Button(themeMode == "light" ? "☾" : "☀") {
                themeMode = themeMode == "dark" ? "light" : "dark"
            }
            .font(.system(size: 16)).foregroundColor(pal.accent)
            .frame(width: 42, height: 40)
            .background(Capsule().fill(pal.btn).overlay(Capsule().stroke(pal.line, lineWidth: 1)))
        }
        .padding(.horizontal, 16).padding(.vertical, 10)
    }

    private var footer: some View {
        HStack(spacing: 8) {
            Text("skyV v2.0.0").font(.system(size: 11)).foregroundColor(pal.muted)
            Spacer()
            Button(action: openContact) {
                Text(s("تواصل مع المطور", "Contact the developer"))
                    .font(.system(size: 13, weight: .bold)).foregroundColor(pal.accent)
                    .padding(.horizontal, 14).padding(.vertical, 6)
                    .background(Capsule().fill(pal.btn).overlay(Capsule().stroke(pal.accent, lineWidth: 1)))
            }
            Spacer()
            Text("Created by FZA3HA").font(.system(size: 11)).foregroundColor(pal.muted)
        }
        .padding(.horizontal, 16).padding(.vertical, 10)
    }

    // MARK: - form

    private var formCard: some View {
        VStack(alignment: isAr ? .trailing : .leading, spacing: 10) {
            Text(s("تحميل جديد", "New Download")).font(.system(size: 20, weight: .bold)).foregroundColor(pal.text)
            Text(s("ألصق رابط فيديو أو أغنية، أو حوّل ملف فيديو محلي إلى صوت.", "Paste a video or song link, or convert a local video to audio."))
                .font(.system(size: 13)).foregroundColor(pal.muted)

            Text(s("رابط الفيديو / الأغنية", "Video / audio link")).font(.system(size: 13, weight: .bold)).foregroundColor(pal.muted)
            HStack(spacing: 8) {
                TextField("https://…", text: $urlText)
                    .textFieldStyle(.plain)
                    .padding(12)
                    .background(RoundedRectangle(cornerRadius: 14).fill(pal.field).overlay(RoundedRectangle(cornerRadius: 14).stroke(pal.line, lineWidth: 1)))
                    .foregroundColor(pal.text)
                    .autocapitalization(.none)
                    .keyboardType(.URL)
                    .onChange(of: urlText) { new in scheduleProbe(new) }
                Button(action: performInputAction) {
                    Text(mode == .convert ? s("تصفح", "Browse") : s("لصق", "Paste"))
                        .font(.system(size: 14, weight: .bold)).foregroundColor(pal.onAccent)
                        .padding(.horizontal, 16).padding(.vertical, 10)
                        .background(Capsule().fill(pal.accent))
                }
            }

            if mode == .convert {
                Button(action: { showImporter = true }) {
                    Text(s("اختر ملف فيديو محلي", "Choose a local video file"))
                        .font(.system(size: 14, weight: .bold)).foregroundColor(pal.text)
                        .frame(maxWidth: .infinity).padding(.vertical, 10)
                        .background(Capsule().fill(pal.btn))
                }
                if !localName.isEmpty {
                    Text(localName).font(.system(size: 12)).foregroundColor(pal.muted)
                }
            }

            Text(s("نوع التحميل", "Download type")).font(.system(size: 13, weight: .bold)).foregroundColor(pal.muted)
            HStack(spacing: 8) {
                modeButton(.video, s("فيديو", "Video"))
                modeButton(.audio, s("صوت MP3", "MP3 Audio"))
                modeButton(.convert, s("تحويل ملف", "Convert file"))
            }

            if mode == .video {
                HStack(spacing: 10) {
                    Text(s("الجودة", "Quality")).font(.system(size: 13, weight: .bold)).foregroundColor(pal.muted)
                    Picker("", selection: $selectedQuality) {
                        ForEach(qualities.indices, id: \.self) { i in
                            Text(qualities[i] == 0 ? s("أعلى جودة متاحة", "Best available") : "\(qualities[i])p").tag(i)
                        }
                    }
                    .pickerStyle(.menu)
                    .frame(maxWidth: .infinity)
                    .padding(.horizontal, 10).padding(.vertical, 6)
                    .background(RoundedRectangle(cornerRadius: 12).fill(pal.field).overlay(RoundedRectangle(cornerRadius: 12).stroke(pal.line, lineWidth: 1)))
                    .foregroundColor(pal.text)
                }
            }

            Text(s("مجلد الحفظ: التنزيلات / skyV", "Save to: Downloads / skyV")).font(.system(size: 12)).foregroundColor(pal.muted)

            Toggle(isOn: $openAfter) {
                Text(s("فتح الملف تلقائيًا بعد التحميل", "Open file automatically when done"))
                    .font(.system(size: 13)).foregroundColor(pal.text)
            }
            .tint(pal.accent)

            if !msg.isEmpty {
                Text(msg).font(.system(size: 13)).foregroundColor(msgIsError ? pal.red : pal.muted)
            }

            Button(action: addToQueue) {
                Text(s("＋  إضافة إلى قائمة التحميل", "＋  Add to download list"))
                    .font(.system(size: 16, weight: .bold)).foregroundColor(pal.onAccent)
                    .frame(maxWidth: .infinity).padding(.vertical, 14)
                    .background(RoundedRectangle(cornerRadius: 16).fill(pal.accent))
            }
        }
        .cardStyle(pal)
    }

    private func modeButton(_ kind: TaskKind, _ title: String) -> some View {
        let active = mode == kind
        return Button(title) { setMode(kind) }
            .font(.system(size: 14, weight: .bold))
            .foregroundColor(active ? pal.onAccent : pal.muted)
            .frame(maxWidth: .infinity).padding(.vertical, 10)
            .background(Capsule().fill(active ? pal.accent : pal.btn))
    }

    private var queueHeader: some View {
        HStack {
            Text(s("قائمة التحميل", "Download Queue")).font(.system(size: 20, weight: .bold)).foregroundColor(pal.text)
            Spacer()
            Text("\(s("قيد التحميل", "Active")) \(manager.runningCount)/5 · \(s("في الانتظار", "Waiting")) \(manager.waitingCount)")
                .font(.system(size: 12)).foregroundColor(pal.muted)
        }
    }

    @ViewBuilder
    private var taskList: some View {
        if manager.tasks.isEmpty {
            Text(s("لا توجد تحميلات بعد\nأضف رابطًا من الأعلى لتبدأ", "No downloads yet\nAdd a link above to start"))
                .font(.system(size: 14)).foregroundColor(pal.muted)
                .frame(maxWidth: .infinity).padding(.vertical, 36)
        } else {
            VStack(spacing: 10) {
                ForEach(manager.tasks) { task in
                    TaskCardView(task: task, pal: pal, lang: lang,
                                 onAction: { handleAction(task) },
                                 onCancel: { handleCancel(task) })
                }
            }
        }
    }

    private var tips: some View {
        Text(s("• حتى 5 تحميلات معًا والباقي في الانتظار بالترتيب\n• إيقاف مؤقت / استئناف / إلغاء لكل ملف على حدة",
               "• Up to 5 downloads at once; the rest wait in order\n• Pause / resume / cancel each file independently"))
            .font(.system(size: 12)).foregroundColor(pal.muted)
            .frame(maxWidth: .infinity, alignment: isAr ? .trailing : .leading)
    }

    // MARK: - actions

    private func setMsg(_ text: String, error: Bool) {
        msg = text; msgIsError = error
    }

    private func setMode(_ kind: TaskKind) {
        mode = kind
        lastProbe = nil; lastProbeURL = ""; qualities = [0]; selectedQuality = 0
    }

    private func performInputAction() {
        if mode == .convert { showImporter = true; return }
        if urlText.trimmingCharacters(in: .whitespaces).isEmpty {
            if let clip = UIPasteboard.general.string, !clip.isEmpty {
                urlText = clip.trimmingCharacters(in: .whitespacesAndNewlines)
            } else {
                setMsg(s("الحافظة فارغة", "Clipboard is empty"), error: true)
            }
        } else {
            urlText = ""
        }
    }

    private func scheduleProbe(_ url: String) {
        probeTask?.cancel()
        guard mode != .convert else { return }
        let trimmed = url.trimmingCharacters(in: .whitespaces)
        guard trimmed.hasPrefix("http") else { return }
        probeTask = Task {
            try? await Task.sleep(nanoseconds: 700_000_000)
            if Task.isCancelled { return }
            do {
                let p = try await Extractor.probe(trimmed)
                await MainActor.run {
                    lastProbe = p; lastProbeURL = trimmed
                    if p.isMusic && mode == .video {
                        mode = .audio
                        setMsg(s("تم اكتشاف أنها أغنية — اخترنا صوت MP3 تلقائيًا", "Detected a song — switched to MP3 audio automatically"), error: false)
                    }
                    let hs = p.videoByHeight.keys.sorted(by: >)
                    qualities = hs.isEmpty ? [0] : hs
                    selectedQuality = 0
                }
            } catch { /* silent probe like desktop fetch */ }
        }
    }

    private func addToQueue() {
        if updater.blocked {
            setMsg(s("التحميل والتحويل متوقفان — حدّث التطبيق أولًا (الأيقونة فوق).", "Downloads and conversions are blocked — update the app first (icon above)."), error: true)
            showUpdateAlert = true
            return
        }
        if mode == .convert {
            guard let file = localFile else {
                setMsg(s("اختر ملف فيديو موجودًا أولًا", "Choose a video file first"), error: true); return
            }
            let name = (file.lastPathComponent as NSString).deletingPathExtension
            manager.add(TaskItem(urlString: "", title: name, kind: .convert, localFile: file, ext: "m4a", mime: "audio/mp4"))
            setMsg(s("تمت الإضافة إلى قائمة التحميل", "Added to the download list"), error: false)
            return
        }
        let url = urlText.trimmingCharacters(in: .whitespaces)
        guard url.hasPrefix("http://") || url.hasPrefix("https://") else {
            setMsg(s("أدخل رابطًا صحيحًا يبدأ بـ http/https", "Enter a valid http/https link"), error: true); return
        }
        setMsg(s("جاري فحص الرابط...", "Checking the link..."), error: false)
        Task {
            do {
                if url.contains("/playlist/") || url.contains("/album/"), mode == .audio {
                    let probes = try await Extractor.probeList(url)
                    let ok = probes.filter { $0.audioURL != nil }
                    await MainActor.run {
                        if ok.isEmpty {
                            setMsg(s("لم يُعثر على الأغنية على مصدر عام", "No public source found for the track"), error: true)
                        } else {
                            for p in ok {
                                manager.add(TaskItem(urlString: url, title: sanitized(p.title ?? "Spotify track"),
                                                     kind: .audio, directURL: p.audioURL, ext: extFor(p.mime, audio: true), mime: p.mime ?? "audio/mp4"))
                            }
                            setMsg(s("تمت إضافة \(ok.count) أغنية إلى قائمة التحميل", "\(ok.count) tracks added to the download list"), error: false)
                        }
                    }
                    return
                }
                var p = (url == lastProbeURL) ? lastProbe : nil
                if p == nil {
                    p = try await Extractor.probe(url)
                    lastProbe = p; lastProbeURL = url
                }
                guard let probe = p else { return }
                await MainActor.run {
                    let direct: URL?
                    let ext: String; let mime: String
                    if mode == .audio {
                        direct = probe.audioURL
                        ext = extFor(probe.mime, audio: true); mime = probe.mime ?? "audio/mp4"
                    } else {
                        let chosenQ = qualities.indices.contains(selectedQuality) ? qualities[selectedQuality] : nil
                        direct = (chosenQ.flatMap { probe.videoByHeight[$0] }) ?? probe.videoByHeight[probe.videoByHeight.keys.max() ?? 0] ?? probe.videoByHeight[0]
                        ext = extFor(probe.mime, audio: false); mime = probe.mime ?? "video/mp4"
                    }
                    guard let d = direct else {
                        setMsg(s("لم يُعثر على مسار مناسب", "No suitable stream found"), error: true); return
                    }
                    let title = probe.title ?? probe.filename?.split(separator: ".").first.map(String.init) ?? (URL(string: url)?.host ?? "skyV")
                    let quality: Int? = (mode == .video && !qualities.isEmpty && selectedQuality < qualities.count) ? qualities[selectedQuality] : nil
                    manager.add(TaskItem(urlString: url, title: sanitized(title), kind: mode,
                                         quality: quality, directURL: d, ext: ext, mime: mime))
                    setMsg(s("تمت الإضافة إلى قائمة التحميل", "Added to the download list"), error: false)
                }
            } catch {
                await MainActor.run { setMsg(errorText(error), error: true) }
            }
        }
    }

    private func extFor(_ mime: String?, audio: Bool) -> String {
        guard let m = mime?.lowercased() else { return audio ? "m4a" : "mp4" }
        if m.contains("webm") { return "webm" }
        if m.contains("mp4") { return audio ? "m4a" : "mp4" }
        if m.contains("mpeg") { return "mp3" }
        if m.contains("ogg") || m.contains("opus") { return "opus" }
        return audio ? "m4a" : "mp4"
    }

    private func sanitized(_ t: String) -> String {
        let bad = CharacterSet(charactersIn: "\\/:*?\"<>|")
        let c = t.components(separatedBy: bad).joined(separator: "_").trimmingCharacters(in: .whitespaces)
        return c.isEmpty ? "skyV" : c
    }

    private func errorText(_ e: Error) -> String {
        let code = (e as? ProbeError)?.errorDescription ?? e.localizedDescription
        switch code {
        case "unsupported_link": return s("الرابط غير مدعوم مباشرة", "This link is not directly supported")
        case "spotify_not_found": return s("لم يُعثر على الأغنية على مصدر عام", "No public source found for the track")
        case "no_audio": return s("الملف لا يحتوي على صوت", "The file has no audio")
        default: return s("حدث خطأ: \(code)", "Error: \(code)")
        }
    }

    private func handleAction(_ task: TaskItem) {
        switch task.state {
        case .running: manager.pause(task)
        case .paused, .error: manager.resume(task)
        case .done:
            if let out = task.outputURL { shareURL = out }
        case .cancelled: manager.remove(task)
        case .queued: manager.pause(task)
        }
    }

    private func handleCancel(_ task: TaskItem) {
        manager.cancel(task)
    }

    private func openContact() {
        if let u = URL(string: "https://fza3ha.github.io/") { UIApplication.shared.open(u) }
    }
}

private struct IdentifiableURL: Identifiable { let url: URL; var id: String { url.absoluteString } }

private struct ShareSheet: UIViewControllerRepresentable {
    let url: URL
    func makeUIViewController(context: Context) -> UIActivityViewController {
        UIActivityViewController(activityItems: [url], applicationActivities: nil)
    }
    func updateUIViewController(_ uiViewController: UIActivityViewController, context: Context) {}
}

private struct TaskCardView: View {
    @ObservedObject var task: TaskItem
    let pal: Palette
    let lang: String
    let onAction: () -> Void
    let onCancel: () -> Void

    private func s(_ ar: String, _ en: String) -> String { lang == "ar" ? ar : en }

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 8) {
                Text(task.title).font(.system(size: 14, weight: .bold)).foregroundColor(pal.text).lineLimit(1)
                Spacer()
                Text(badge).font(.system(size: 11, weight: .bold)).foregroundColor(pal.accent)
                    .padding(.horizontal, 8).padding(.vertical, 3)
                    .background(Capsule().fill(pal.btn))
            }
            HStack {
                Text(statusText).font(.system(size: 12)).foregroundColor(statusColor)
                Spacer()
                Text("\(Int(task.progress * 100))%").font(.system(size: 12, weight: .bold)).foregroundColor(pal.text)
            }
            ProgressView(value: task.progress)
                .progressViewStyle(.linear)
                .tint(barColor)
            HStack(spacing: 8) {
                Button(actionText, action: onAction)
                    .font(.system(size: 13, weight: .bold)).foregroundColor(pal.text)
                    .padding(.horizontal, 14).padding(.vertical, 7)
                    .background(Capsule().fill(pal.btn))
                Spacer()
                if task.state != .done {
                    Button(s("إلغاء", "Cancel"), action: onCancel)
                        .font(.system(size: 13, weight: .bold)).foregroundColor(pal.red)
                        .padding(.horizontal, 14).padding(.vertical, 7)
                        .background(Capsule().fill(pal.btn))
                }
            }
        }
        .padding(14)
        .background(RoundedRectangle(cornerRadius: 16).fill(pal.field).overlay(RoundedRectangle(cornerRadius: 16).stroke(pal.line, lineWidth: 1)))
    }

    private var badge: String {
        switch task.kind {
        case .audio: return "MP3"
        case .convert: return s("فيديو ← صوت", "Video → Audio")
        case .video:
            if let q = task.quality, q > 0 { return "MP4 · \(q)p" }
            return "MP4"
        }
    }

    private var statusText: String {
        switch task.state {
        case .queued: return s("في الانتظار", "Waiting")
        case .running: return task.kind == .convert ? s("جاري التحويل", "Converting") : s("جاري التحميل", "Downloading")
        case .paused: return s("متوقف مؤقتًا", "Paused")
        case .done: return s("تم بنجاح", "Done")
        case .error(let m): return "\(s("فشل", "Failed")): \(m)"
        case .cancelled: return s("تم الإلغاء", "Cancelled")
        }
    }

    private var statusColor: Color {
        switch task.state {
        case .done: return pal.green
        case .error, .cancelled: return pal.red
        default: return pal.muted
        }
    }

    private var barColor: Color {
        switch task.state {
        case .done: return pal.green
        case .error, .cancelled: return pal.red
        case .paused: return pal.muted
        default: return pal.accent
        }
    }

    private var actionText: String {
        switch task.state {
        case .running: return s("إيقاف مؤقت", "Pause")
        case .paused, .error: return s("استئناف", "Resume")
        case .done: return s("فتح", "Open")
        case .cancelled: return s("إزالة", "Remove")
        case .queued: return s("في الانتظار", "Waiting")
        }
    }
}
