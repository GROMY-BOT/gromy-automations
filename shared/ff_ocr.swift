import Foundation
import Vision
import PDFKit
import AppKit

func read(_ image: CGImage) {
    let req = VNRecognizeTextRequest()
    req.recognitionLevel = .accurate
    try? VNImageRequestHandler(cgImage: image, options: [:]).perform([req])
    for o in req.results ?? [] { if let t = o.topCandidates(1).first { print(t.string) } }
}

let url = URL(fileURLWithPath: CommandLine.arguments[1])
if url.pathExtension.lowercased() == "pdf" {
    guard let doc = PDFDocument(url: url) else { exit(1) }
    for i in 0..<min(doc.pageCount, 20) {
        guard let page = doc.page(at: i) else { continue }
        let box = page.bounds(for: .mediaBox)
        let img = page.thumbnail(of: NSSize(width: box.width * 2, height: box.height * 2), for: .mediaBox)
        if let cg = img.cgImage(forProposedRect: nil, context: nil, hints: nil) { read(cg) }
    }
} else {
    guard let src = CGImageSourceCreateWithURL(url as CFURL, nil) else { exit(1) }
    let opts: [CFString: Any] = [kCGImageSourceCreateThumbnailFromImageAlways: true,
                                 kCGImageSourceCreateThumbnailWithTransform: true,
                                 kCGImageSourceThumbnailMaxPixelSize: 3000]
    guard let cg = CGImageSourceCreateThumbnailAtIndex(src, 0, opts as CFDictionary) else { exit(1) }
    read(cg)
}
