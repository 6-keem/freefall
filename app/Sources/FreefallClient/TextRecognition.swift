import CoreGraphics
import Foundation
import ImageIO
import Vision

/// One line of text found in a frame, with its box in frame pixels (origin top-left).
public struct RecognizedText: Equatable, Sendable {
    public var text: String
    public var rect: CGRect
    public init(text: String, rect: CGRect) {
        self.text = text
        self.rect = rect
    }
}

/// Test seam for on-device text recognition: tests return fixed boxes, the
/// Vision implementation reads synthetic frames without any network call.
public protocol TextRecognizing {
    func recognize(jpeg: Data, width: Int, height: Int) -> [RecognizedText]
}

public enum TextRecognition {
    public static let maxRows = 60

    /// Language subtags: "zh-Hans-CN" -> ("zh", "hans"); "en-US" -> ("en", nil).
    static func languageParts(_ identifier: String) -> (primary: String, script: String?) {
        let parts = identifier.split(whereSeparator: { $0 == "-" || $0 == "_" }).map(String.init)
        let primary = parts.first?.lowercased() ?? ""
        let script = parts.dropFirst().first { $0.count == 4 && $0.allSatisfy(\.isLetter) }?.lowercased()
        return (primary, script)
    }

    /// Whether a supported language covers the preferred one. A script
    /// mismatch matters: zh-Hans does not cover zh-Hant-TW on some Macs.
    static func covers(fast: String, preferred: String) -> Bool {
        let f = languageParts(fast), p = languageParts(preferred)
        guard !p.primary.isEmpty, f.primary == p.primary else { return false }
        if let ps = p.script, let fs = f.script { return ps == fs }
        return true
    }

    /// The fast recognizer does not cover every language (for example Chinese
    /// on some Macs). Use the accurate path when the user's preferred language
    /// is not in the fast language list.
    public static func needsAccurate(preferred: [String], fastSupported: [String]) -> Bool {
        guard let first = preferred.first, !fastSupported.isEmpty else { return false }
        return !fastSupported.contains { covers(fast: $0, preferred: first) }
    }

    /// The user's languages the recognizer knows, in their order, then English.
    /// Automatic detection reads short Korean words as Chinese ("저장"), so it is
    /// only for a first language the recognizer does not name.
    public static func languages(preferred: [String], supported: [String]) -> [String] {
        var out: [String] = []
        for p in preferred + ["en-US"] {
            if let s = supported.first(where: { covers(fast: $0, preferred: p) }), !out.contains(s) { out.append(s) }
        }
        guard let first = preferred.first, supported.contains(where: { covers(fast: $0, preferred: first) }) else { return [] }
        return out
    }

    /// The language lists to read a frame with. One request reads Korean or
    /// Japanese and Chinese, whichever comes first, never both: a user of both
    /// gets a second request for the other.
    static func passes(_ languages: [String]) -> [[String]] {
        func korean(_ l: String) -> Bool { languageParts(l).primary == "ko" }
        let cjk = languages.filter { ["ko", "ja", "zh"].contains(languageParts($0).primary) }
        guard let first = cjk.first, first == languages.first,
              let other = cjk.first(where: { korean($0) != korean(first) }) else { return [languages] }
        return [languages, [other, "en-US"]]
    }

    /// Whether a reading holds a lone Korean letter (ㅅ) or a symbol (☆, ~, <).
    static func hasStrayMarks(_ text: String) -> Bool {
        text.unicodeScalars.contains {
            (0x3131...0x318E).contains($0.value)
                || [.mathSymbol, .modifierSymbol, .otherSymbol].contains($0.properties.generalCategory)
        }
    }

    /// Lines of a second pass are added; where both passes read the same place,
    /// the more confident one stays. On a tie the first stays, unless only it
    /// holds stray marks: Korean reads "次へ" as "☆ㅅ".
    static func merge(_ first: [(row: RecognizedText, confidence: Float)],
                      _ second: [(row: RecognizedText, confidence: Float)]) -> [(row: RecognizedText, confidence: Float)] {
        func samePlace(_ a: CGRect, _ b: CGRect) -> Bool {
            let i = a.intersection(b)
            return i.width * i.height > 0.5 * min(a.width * a.height, b.width * b.height)
        }
        func beats(_ new: (row: RecognizedText, confidence: Float), _ old: (row: RecognizedText, confidence: Float)) -> Bool {
            new.confidence != old.confidence ? new.confidence > old.confidence
                : hasStrayMarks(old.row.text) && !hasStrayMarks(new.row.text)
        }
        var out = first
        for line in second where out.allSatisfy({ !samePlace($0.row.rect, line.row.rect) || beats(line, $0) }) {
            out.removeAll { samePlace($0.row.rect, line.row.rect) }
            out.append(line)
        }
        return out
    }

    /// Convert a Vision normalized box (origin bottom-left) to frame pixels (origin top-left).
    public static func frameRect(normalized box: CGRect, width: Int, height: Int) -> CGRect {
        let w = CGFloat(max(1, width)), h = CGFloat(max(1, height))
        return CGRect(x: box.minX * w, y: (1 - box.maxY) * h, width: box.width * w, height: box.height * h)
    }

    /// Clean, clamp, order and cap recognized rows. Vision already returns lines,
    /// so there is no separate word grouping.
    // ponytail: one row per Vision observation; add word-to-line merging only if a recognizer seam returns word boxes.
    public static func rows(_ items: [RecognizedText], width: Int, height: Int, limit: Int = maxRows) -> [RecognizedText] {
        let bounds = CGRect(x: 0, y: 0, width: max(1, width), height: max(1, height))
        let cleaned: [RecognizedText] = items.compactMap { item in
            let text = item.text.split(whereSeparator: \.isWhitespace).joined(separator: " ")
            guard !text.isEmpty, item.rect.width >= 1, item.rect.height >= 1 else { return nil }
            let r = item.rect.intersection(bounds)
            guard r.width >= 1, r.height >= 1 else { return nil }
            return RecognizedText(text: text, rect: r)
        }
        let ordered = cleaned.sorted { a, b in
            let ay = Int(a.rect.midY / 8), by = Int(b.rect.midY / 8)
            return ay != by ? ay < by : a.rect.minX < b.rect.minX
        }
        return Array(ordered.prefix(max(0, limit)))
    }
}

/// Apple's Vision text recognition, on-device only.
public struct VisionTextRecognizer: TextRecognizing {
    let preferredLanguages: [String]

    public init(preferredLanguages: [String] = Locale.preferredLanguages) {
        self.preferredLanguages = preferredLanguages
    }

    private static let lock = NSLock()
    nonisolated(unsafe) private static var preparing = false
    nonisolated(unsafe) private static var ready = false

    /// The first recognition of a newly built app loads the system's model and
    /// can take over 20 seconds. It runs in the background on the first frame;
    /// until it is done there is no text, so the app's controls are not held up.
    public func recognize(jpeg: Data, width: Int, height: Int) -> [RecognizedText] {
        Self.lock.lock()
        let (isReady, start) = (Self.ready, !Self.ready && !Self.preparing)
        if start { Self.preparing = true }
        Self.lock.unlock()
        if isReady { return recognizeNow(jpeg: jpeg, width: width, height: height) }
        if start {
            DispatchQueue.global(qos: .utility).async {
                _ = recognizeNow(jpeg: jpeg, width: width, height: height)
                Self.lock.lock()
                Self.ready = true
                Self.lock.unlock()
            }
        }
        return []
    }

    func recognizeNow(jpeg: Data, width: Int, height: Int) -> [RecognizedText] {
        guard let source = CGImageSourceCreateWithData(jpeg as CFData, nil),
              let image = CGImageSourceCreateImageAtIndex(source, 0, nil) else { return [] }
        var requests = [VNRecognizeTextRequest()]
        let probe = VNRecognizeTextRequest()
        probe.recognitionLevel = .fast
        let fastLanguages = (try? probe.supportedRecognitionLanguages()) ?? []
        let accurate = TextRecognition.needsAccurate(preferred: preferredLanguages, fastSupported: fastLanguages)
        if accurate {
            let languages = TextRecognition.languages(preferred: preferredLanguages,
                                                      supported: (try? requests[0].supportedRecognitionLanguages()) ?? [])
            if languages.isEmpty {
                requests[0].automaticallyDetectsLanguage = true
            } else {
                requests = TextRecognition.passes(languages).map {
                    let request = VNRecognizeTextRequest()
                    request.recognitionLanguages = $0
                    return request
                }
            }
        }
        for request in requests {
            request.recognitionLevel = accurate ? .accurate : .fast
            request.usesLanguageCorrection = false
        }
        do {
            try VNImageRequestHandler(cgImage: image, options: [:]).perform(requests)
        } catch {
            return []
        }
        let found = requests.map { request in
            (request.results ?? []).compactMap { observation -> (row: RecognizedText, confidence: Float)? in
                guard let candidate = observation.topCandidates(1).first else { return nil }
                let text = candidate.string.trimmingCharacters(in: .whitespacesAndNewlines)
                guard !text.isEmpty else { return nil }
                let rect = TextRecognition.frameRect(normalized: observation.boundingBox, width: width, height: height)
                return (RecognizedText(text: text, rect: rect), candidate.confidence)
            }
        }.reduce([], TextRecognition.merge)
        return TextRecognition.rows(found.map(\.row), width: width, height: height)
    }
}
