// Run inside the local preview only. Input image and text never touch disk.
import Foundation
import Vision
import ImageIO

let input = FileHandle.standardInput.readDataToEndOfFile()
guard input.count <= 5 * 1024 * 1024,
      let src = CGImageSourceCreateWithData(input as CFData, nil),
      let props = CGImageSourceCopyPropertiesAtIndex(src, 0, nil) as? [CFString: Any],
      let w = props[kCGImagePropertyPixelWidth] as? Int, let h = props[kCGImagePropertyPixelHeight] as? Int,
      w > 0, h > 0, w <= 12000, h <= 12000, w*h <= 24000000 else { exit(2) }
let request = VNRecognizeTextRequest()
request.recognitionLevel = .accurate
request.recognitionLanguages = ["zh-Hans", "en-US"]
request.usesLanguageCorrection = false
request.minimumTextHeight = 0.002
do {
    try VNImageRequestHandler(data: input).perform([request])
    let pieces = (request.results ?? []).sorted { $0.boundingBox.midY > $1.boundingBox.midY }
    var lines: [[VNRecognizedTextObservation]] = []
    for piece in pieces {
        if let prev = lines.last?.first?.boundingBox,
           abs(piece.boundingBox.midY - prev.midY) < 0.45 * min(prev.height, piece.boundingBox.height) {
            lines[lines.count-1].append(piece)
        } else { lines.append([piece]) }
    }
    let text = lines.map { line in
        line.sorted { $0.boundingBox.minX < $1.boundingBox.minX }
            .compactMap { $0.topCandidates(1).first?.string }.joined(separator: " ")
    }.joined(separator: "\n")
    FileHandle.standardOutput.write(Data(text.utf8))
} catch { exit(3) }
