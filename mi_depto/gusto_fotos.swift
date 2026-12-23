// Lee rutas de fotos por stdin; escribe una línea JSON por foto: etiquetas y huella visual.
import Foundation
import Vision
while let ruta = readLine() {
    autoreleasepool {
        let h = VNImageRequestHandler(url: URL(fileURLWithPath: ruta), options: [:])
        let c = VNClassifyImageRequest(), f = VNGenerateImageFeaturePrintRequest()
        f.revision = VNGenerateImageFeaturePrintRequestRevision2  // fija: las huellas guardadas son de esta versión
        do { try h.perform([c, f]) } catch { return }
        guard let o = f.results?.first else { return }
        var v = [Float](repeating: 0, count: o.elementCount)
        guard o.elementType == .float else { return }
        _ = v.withUnsafeMutableBytes { o.data.copyBytes(to: $0) }
        var e: [String: Double] = [:]
        for r in c.results ?? [] where r.confidence > 0.05 { e[r.identifier] = Double(r.confidence) }
        let s: [String: Any] = ["ruta": ruta, "etiquetas": e, "huella": v.map { Double($0) }]
        if let d = try? JSONSerialization.data(withJSONObject: s) { print(String(data: d, encoding: .utf8)!) }
    }
}
