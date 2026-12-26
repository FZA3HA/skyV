import Foundation
import UIKit

enum TaskKind { case video, audio, convert }

enum TaskState: Equatable {
    case queued, running, paused, done, error(String), cancelled
}

final class TaskItem: ObservableObject, Identifiable {
    let id = UUID()
    var urlString: String
    @Published var title: String
    let kind: TaskKind
    var quality: Int? = nil
    var directURL: URL? = nil
    var localFile: URL? = nil          // convert source (copied into tmp)
    var ext: String = "mp4"
    var mime: String = "video/mp4"
    @Published var state: TaskState = .queued
    @Published var progress: Double = 0
    var outputURL: URL? = nil
    var downloadTask: URLSessionDownloadTask? = nil
    var resumeDataPath: URL? = nil
    var pauseRequested = false
    var cancelRequested = false
    var convertTask: Task<Void, Never>? = nil

    init(urlString: String, title: String, kind: TaskKind, quality: Int? = nil,
         directURL: URL? = nil, localFile: URL? = nil, ext: String = "mp4", mime: String = "video/mp4") {
        self.urlString = urlString
        self.title = title
        self.kind = kind
        self.quality = quality
        self.directURL = directURL
        self.localFile = localFile
        self.ext = ext
        self.mime = mime
    }
}

/// Download queue: max 5 concurrent (like desktop/Android), background
/// URLSession so downloads continue when the app is suspended.
final class DownloadManager: NSObject, ObservableObject, URLSessionDownloadDelegate {
    static let shared = DownloadManager()

    static let maxConcurrent = 5
    @Published private(set) var tasks: [TaskItem] = []
    var onDone: ((TaskItem) -> Void)?

    private var session: URLSession!
    private let queue = DispatchQueue(label: "com.fza3ha.skyv.engine")

    override init() {
        super.init()
        let config = URLSessionConfiguration.background(withIdentifier: "com.fza3ha.skyv.downloads")
        config.sessionSendsLaunchEvents = true
        session = URLSession(configuration: config, delegate: self, delegateQueue: OperationQueue())
    }

    var runningCount: Int { tasks.filter { if case .running = $0.state { return true }; return false }.count }
    var waitingCount: Int { tasks.filter { $0.state == .queued }.count }

    @discardableResult
    func add(_ task: TaskItem) -> TaskItem {
        queue.async {
            self.tasks.append(task)
            self.schedule()
        }
        return task
    }

    private func schedule() {
        while runningCount < Self.maxConcurrent,
              let next = tasks.first(where: { $0.state == .queued }) {
            start(next)
        }
    }

    private func start(_ task: TaskItem) {
        task.state = .running
        task.pauseRequested = false
        task.cancelRequested = false
        if task.kind == .convert {
            startConvert(task)
            return
        }
        guard let url = task.directURL ?? URL(string: task.urlString) else {
            task.state = .error("bad_url"); schedule(); return
        }
        let dt: URLSessionDownloadTask
        if let resumePath = task.resumeDataPath, FileManager.default.fileExists(atPath: resumePath.path),
           let data = try? Data(contentsOf: resumePath) {
            dt = session.downloadTask(withResumeData: data)
        } else {
            dt = session.downloadTask(with: url)
        }
        task.downloadTask = dt
        dt.resume()
    }

    func pause(_ task: TaskItem) {
        task.pauseRequested = true
        if task.state == .queued {
            task.state = .paused
            return
        }
        if task.kind == .convert {
            task.convertTask?.cancel()
            return
        }
        task.downloadTask?.cancel(byProducingResumeData: { data in
            if let data = data {
                let path = self.resumePath(for: task)
                try? data.write(to: path)
                task.resumeDataPath = path
            }
            DispatchQueue.main.async {
                if task.cancelRequested {
                    task.state = .cancelled
                } else {
                    task.state = .paused
                    task.pauseRequested = false
                }
                task.downloadTask = nil
                self.schedule()
            }
        })
    }

    func resume(_ task: TaskItem) {
        switch task.state {
        case .paused, .error: break
        default: return
        }
        task.state = .queued
        task.pauseRequested = false
        task.cancelRequested = false
        // resume-priority: move ahead of plain waiting tasks
        if let idx = tasks.firstIndex(where: { $0.id == task.id }) {
            tasks.remove(at: idx)
            let insertAt = tasks.firstIndex(where: { $0.state == .queued }) ?? tasks.count
            tasks.insert(task, at: insertAt)
        }
        schedule()
    }

    func cancel(_ task: TaskItem) {
        task.cancelRequested = true
        task.pauseRequested = false
        if task.state == .queued || task.state == .paused {
            finishCancelled(task)
            schedule()
            return
        }
        if task.kind == .convert { task.convertTask?.cancel() }
        else { task.downloadTask?.cancel() }
    }

    func remove(_ task: TaskItem) {
        if task.state == .running { task.cancelRequested = true; task.downloadTask?.cancel(); task.convertTask?.cancel(); return }
        withAnimationFix { tasks.removeAll { $0.id == task.id } }
        if let p = task.resumeDataPath { try? FileManager.default.removeItem(at: p) }
    }

    private func finishCancelled(_ task: TaskItem) {
        task.state = .cancelled
        task.downloadTask = nil
        if let p = task.resumeDataPath { try? FileManager.default.removeItem(at: p); task.resumeDataPath = nil }
    }

    private func withAnimationFix(_ body: () -> Void) { body() }

    private func resumePath(for task: TaskItem) -> URL {
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent("skyv_resume", isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir.appendingPathComponent("\(task.id.uuidString).data")
    }

    private func outputDir() -> URL {
        let base = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
        let dir = base.appendingPathComponent("skyV", isDirectory: true)
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        return dir
    }

    private func sanitize(_ name: String) -> String {
        let bad = CharacterSet(charactersIn: "\\/:*?\"<>|")
        let cleaned = name.components(separatedBy: bad).joined(separator: "_").trimmingCharacters(in: .whitespaces)
        return cleaned.isEmpty ? "skyV" : cleaned
    }

    private func startConvert(_ task: TaskItem) {
        guard let input = task.localFile else {
            task.state = .error("no_file"); schedule(); return
        }
        let out = FileManager.default.temporaryDirectory.appendingPathComponent("\(task.id.uuidString).m4a")
        task.convertTask = Task {
            do {
                try await Converter.convert(input: input, output: out, progress: { p in
                    Task { @MainActor in task.progress = p }
                }, shouldStop: { task.pauseRequested || task.cancelRequested })
                let dest = outputDir().appendingPathComponent(sanitize(task.title) + ".m4a")
                try? FileManager.default.removeItem(at: dest)
                try FileManager.default.moveItem(at: out, to: dest)
                await MainActor.run {
                    task.outputURL = dest; task.state = .done; task.progress = 1
                    self.onDone?(task); self.schedule()
                }
            } catch {
                await MainActor.run {
                    if task.cancelRequested { self.finishCancelled(task) }
                    else if task.pauseRequested { task.state = .paused; task.pauseRequested = false }
                    else { task.state = .error(error.localizedDescription) }
                    self.schedule()
                }
            }
        }
    }

    // MARK: - URLSessionDownloadDelegate

    func urlSession(_ session: URLSession, downloadTask: URLSessionDownloadTask,
                    didFinishDownloadingTo location: URL) {
        guard let task = tasks.first(where: { $0.downloadTask?.taskIdentifier == downloadTask.taskIdentifier || $0.downloadTask === downloadTask }) else { return }
        let dest = outputDir().appendingPathComponent(sanitize(task.title) + "." + task.ext)
        try? FileManager.default.removeItem(at: dest)
        do {
            try FileManager.default.moveItem(at: location, to: dest)
            task.outputURL = dest
            task.state = .done; task.progress = 1
            if let p = task.resumeDataPath { try? FileManager.default.removeItem(at: p); task.resumeDataPath = nil }
            DispatchQueue.main.async { self.onDone?(task) }
        } catch {
            task.state = .error(error.localizedDescription)
        }
        DispatchQueue.main.async { self.schedule() }
    }

    func urlSession(_ session: URLSession, downloadTask: URLSessionDownloadTask,
                    didWriteData bytesWritten: Int64, totalBytesWritten: Int64,
                    totalBytesExpectedToWrite: Int64) {
        guard let task = tasks.first(where: { $0.downloadTask === downloadTask }) else { return }
        if totalBytesExpectedToWrite > 0 {
            let p = Double(totalBytesWritten) / Double(totalBytesExpectedToWrite)
            DispatchQueue.main.async { task.progress = min(max(p, 0), 1) }
        }
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        guard let dt = task as? URLSessionDownloadTask,
              let item = tasks.first(where: { $0.downloadTask === dt }) else { return }
        if let error = error {
            let ns = error as NSError
            if let data = ns.userInfo["NSURLSessionDownloadTaskResumeData"] as? Data {
                let path = resumePath(for: item)
                try? data.write(to: path)
                item.resumeDataPath = path
            }
            if item.cancelRequested || ns.code == NSURLErrorCancelled {
                DispatchQueue.main.async {
                    if item.pauseRequested && !item.cancelRequested {
                        item.state = .paused; item.pauseRequested = false
                    } else {
                        self.finishCancelled(item)
                    }
                    item.downloadTask = nil
                    self.schedule()
                }
            } else if item.pauseRequested {
                DispatchQueue.main.async {
                    item.state = .paused; item.pauseRequested = false; item.downloadTask = nil; self.schedule()
                }
            } else if ns.code != NSURLErrorCancelled {
                DispatchQueue.main.async {
                    item.state = .error(error.localizedDescription); item.downloadTask = nil; self.schedule()
                }
            }
            return
        }
        // success handled in didFinishDownloadingTo
    }
}
