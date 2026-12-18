// Rebuild from the same 64-point vector as Write-BotIcon in status-shortcut.ps1.
// The generated .icns is shipped with the app. Installation needs no compiler.
import AppKit

let output = URL(fileURLWithPath: #filePath).deletingLastPathComponent().appendingPathComponent("NongZuus.icns")
let temporary = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
let set = temporary.appendingPathComponent("NongZuus.iconset")
try FileManager.default.createDirectory(at: set, withIntermediateDirectories: true)
defer { try? FileManager.default.removeItem(at: temporary) }

for points in [16, 32, 128, 256, 512] {
    for scale in [1, 2] {
        let pixels = points * scale
        let context = CGContext(data: nil, width: pixels, height: pixels, bitsPerComponent: 8,
                                bytesPerRow: 0, space: CGColorSpace(name: CGColorSpace.sRGB)!,
                                bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
        let factor = CGFloat(pixels) / 64
        context.translateBy(x: 0, y: CGFloat(pixels))
        context.scaleBy(x: factor, y: -factor)
        context.setFillColor(red: 13/255, green: 63/255, blue: 82/255, alpha: 1)
        context.fillEllipse(in: CGRect(x: 0, y: 0, width: 64, height: 64))
        context.setStrokeColor(red: 1, green: 1, blue: 1, alpha: 1)
        context.setLineJoin(.round)
        context.setLineWidth(7)
        context.addLines(between: [CGPoint(x: 17, y: 46), CGPoint(x: 17, y: 18),
                                   CGPoint(x: 39, y: 46), CGPoint(x: 39, y: 18)])
        context.strokePath()
        context.setFillColor(red: 127/255, green: 1, blue: 212/255, alpha: 1)
        context.fillEllipse(in: CGRect(x: 46, y: 39, width: 10, height: 10))
        let image = NSBitmapImageRep(cgImage: context.makeImage()!)
        let name = "icon_\(points)x\(points)" + (scale == 1 ? "" : "@2x") + ".png"
        try image.representation(using: .png, properties: [:])!.write(to: set.appendingPathComponent(name))
    }
}
let tool = Process()
tool.executableURL = URL(fileURLWithPath: "/usr/bin/iconutil")
tool.arguments = ["-c", "icns", "-o", output.path, set.path]
try tool.run()
tool.waitUntilExit()
precondition(tool.terminationStatus == 0, "iconutil failed")
