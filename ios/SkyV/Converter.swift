import AVFoundation
import Foundation

enum ConvertError: LocalizedError {
    case noAudio, exportFailed, cancelled
    var errorDescription: String? {
        switch self {
        case .noAudio: return "no_audio"
        case .exportFailed: return "convert_failed"
        case .cancelled: return "cancelled"
        }
    }
}

/// Local video -> .m4a audio using AVAssetExportSession (framework only).
enum Converter {
    static func convert(input: URL, output: URL, progress: @escaping (Double) -> Void,
                        shouldStop: @escaping () -> Bool) async throws {
        let asset = AVURLAsset(url: input)
        guard let audioTrack = try await asset.loadTracks(withMediaType: .audio).first else {
            throw ConvertError.noAudio
        }
        let duration = try await asset.load(.duration)
        let composition = AVMutableComposition()
        guard let compTrack = composition.addMutableTrack(withMediaType: .audio,
                                                          preferredTrackID: kCMPersistentTrackID_Invalid) else {
            throw ConvertError.exportFailed
        }
        let range = CMTimeRange(start: .zero, duration: duration)
        try compTrack.insertTimeRange(range, of: audioTrack, at: .zero)

        try? FileManager.default.removeItem(at: output)
        guard let session = AVAssetExportSession(asset: composition, presetName: AVAssetExportPresetHighestQuality) else {
            throw ConvertError.exportFailed
        }
        session.outputURL = output
        session.outputFileType = .m4a

        let poll = Task {
            while session.status == .unknown || session.status == .waiting || session.status == .exporting {
                if shouldStop() { session.cancelExport(); break }
                progress(Double(session.progress))
                try? await Task.sleep(nanoseconds: 200_000_000)
            }
        }
        await session.export()
        poll.cancel()
        if shouldStop() { throw ConvertError.cancelled }
        switch session.status {
        case .completed:
            progress(1.0)
        case .cancelled:
            throw ConvertError.cancelled
        default:
            throw ConvertError.exportFailed
        }
    }
}
