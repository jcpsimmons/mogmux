import CoreGraphics
import CoreText
import Foundation
import zlib

// MARK: - Scene Input / Output Models

struct CrumbInput: Decodable {
    let id: String
    let title: String
    let crowned: Bool?
    let focused: Bool?
    let winning: Bool?
}

struct NodeInput: Decodable {
    let id: String
    let parent_id: String?
    let choice_slot: String?
    let x: Double
    let y: Double
    let z: Double
    let title: String
    let status: String
    let agent: String?
    let turn_count: Int?
    let snippet: String?
    let question: String?
    let prune_reason: String?
    let tab_name: String?
    let children: [String]?
    let in_winning: Bool?
    let in_selected: Bool?
}

struct SceneRequest: Decodable {
    let px_w: Int
    let px_h: Int
    let cols: Int
    let rows: Int
    let yaw: Double
    let pitch: Double
    let cam_dist: Double
    let target: [Double]
    let floor_y: Double
    let selected_id: String?
    let hovered_id: String?
    let crowned_id: String?
    let anim_phase: Double?
    let show_inspector: Bool?
    let auto_orbit: Bool?
    let filter_query: String?
    let status_banner: String?
    let live_count: Int?
    let total_count: Int?
    let max_branches: Int?
    let breadcrumbs: [CrumbInput]?
    let nodes: [NodeInput]
    let out_png: String?
    let encode_protocol: String?
    let image_id: Int?
    let placement_id: Int?
}

struct ProjectedNode {
    let node: NodeInput
    let px: Double
    let py: Double
    let zCam: Double
}

struct ThemeColors {
    let border: (Double, Double, Double)
    let fillTop: (Double, Double, Double)
    let fillBot: (Double, Double, Double)
    let header: (Double, Double, Double)
    let body: (Double, Double, Double)
    let meta: (Double, Double, Double)
    let glow: (Double, Double, Double)
}

struct PlacedCard {
    let pnode: ProjectedNode
    let x: Double
    let y: Double
    let w: Double
    let h: Double
    let tier: Int
    let themeName: String
    let lines: [String]
    let isHovered: Bool
    let isSelected: Bool
    let isCrowned: Bool
}

// MARK: - Fonts & Theme Table

final class FontCache {
    private let baseMono: CTFont
    private let boldMono: CTFont
    private var sizedRegular: [Int: CTFont] = [:]
    private var sizedBold: [Int: CTFont] = [:]

    init() {
        let fallback = CTFontCreateUIFontForLanguage(.userFixedPitch, 12.0, nil)
            ?? CTFontCreateWithName("Menlo-Regular" as CFString, 12.0, nil)
        self.baseMono = fallback
        if let boldCopy = CTFontCreateCopyWithSymbolicTraits(
            fallback, 12.0, nil, .traitBold, .traitBold
        ) {
            self.boldMono = boldCopy
        } else {
            self.boldMono = CTFontCreateWithName("Menlo-Bold" as CFString, 12.0, nil)
        }
    }

    func font(size: Double, bold: Bool = false) -> CTFont {
        let key = max(6, Int((size * 2.0).rounded()))
        let pt = Double(key) / 2.0
        if bold {
            if let cached = sizedBold[key] { return cached }
            let f = CTFontCreateCopyWithAttributes(boldMono, CGFloat(pt), nil, nil)
            sizedBold[key] = f
            return f
        } else {
            if let cached = sizedRegular[key] { return cached }
            let f = CTFontCreateCopyWithAttributes(baseMono, CGFloat(pt), nil, nil)
            sizedRegular[key] = f
            return f
        }
    }
}

private func makeTheme(_ name: String) -> ThemeColors {
    switch name {
    case "sel":
        return ThemeColors(
            border: (0.00, 0.96, 0.94),
            fillTop: (0.04, 0.14, 0.17),
            fillBot: (0.02, 0.08, 0.11),
            header: (0.48, 1.00, 0.98),
            body: (0.93, 0.99, 0.99),
            meta: (0.46, 0.84, 0.86),
            glow: (0.00, 0.92, 0.95)
        )
    case "gold":
        return ThemeColors(
            border: (0.96, 0.77, 0.26),
            fillTop: (0.14, 0.11, 0.03),
            fillBot: (0.08, 0.06, 0.02),
            header: (1.00, 0.89, 0.49),
            body: (0.99, 0.96, 0.86),
            meta: (0.86, 0.69, 0.32),
            glow: (0.98, 0.79, 0.26)
        )
    case "amber":
        return ThemeColors(
            border: (0.97, 0.72, 0.28),
            fillTop: (0.13, 0.09, 0.04),
            fillBot: (0.08, 0.05, 0.02),
            header: (1.00, 0.86, 0.49),
            body: (0.98, 0.94, 0.85),
            meta: (0.82, 0.64, 0.34),
            glow: (0.97, 0.72, 0.28)
        )
    case "magenta":
        return ThemeColors(
            border: (0.73, 0.54, 0.99),
            fillTop: (0.10, 0.07, 0.16),
            fillBot: (0.06, 0.04, 0.10),
            header: (0.86, 0.74, 1.00),
            body: (0.94, 0.90, 0.99),
            meta: (0.65, 0.53, 0.82),
            glow: (0.73, 0.54, 0.99)
        )
    case "red":
        return ThemeColors(
            border: (0.82, 0.28, 0.34),
            fillTop: (0.13, 0.05, 0.07),
            fillBot: (0.08, 0.03, 0.04),
            header: (0.96, 0.48, 0.53),
            body: (0.91, 0.75, 0.77),
            meta: (0.66, 0.37, 0.40),
            glow: (0.85, 0.28, 0.36)
        )
    case "split":
        return ThemeColors(
            border: (0.25, 0.60, 0.46),
            fillTop: (0.05, 0.10, 0.08),
            fillBot: (0.03, 0.06, 0.05),
            header: (0.46, 0.83, 0.67),
            body: (0.82, 0.92, 0.87),
            meta: (0.41, 0.62, 0.53),
            glow: (0.25, 0.68, 0.52)
        )
    default: // "green"
        return ThemeColors(
            border: (0.22, 0.88, 0.67),
            fillTop: (0.04, 0.11, 0.09),
            fillBot: (0.02, 0.07, 0.06),
            header: (0.42, 1.00, 0.81),
            body: (0.90, 0.98, 0.94),
            meta: (0.44, 0.74, 0.63),
            glow: (0.22, 0.88, 0.67)
        )
    }
}

private func statusGlyph(_ st: String) -> String {
    switch st {
    case "waiting_split": return "⚡"
    case "paused": return "⏸"
    case "split": return "◆"
    case "pruned": return "✕"
    case "crowned": return "★"
    default: return "●"
    }
}

private func themeNameForNode(_ n: NodeInput, focusedID: String) -> String {
    if (n.in_winning ?? false) || n.status == "crowned" { return "gold" }
    if n.id == focusedID || (n.in_selected ?? false) { return "sel" }
    if n.status == "pruned" { return "red" }
    if n.status == "waiting_split" { return "amber" }
    if n.status == "paused" { return "magenta" }
    if n.status == "active" { return "green" }
    return "split"
}

// MARK: - Text & Geometry Helpers (Top-Down -> Native CoreGraphics Bottom-Left)

private func wrapWords(_ text: String, maxChars: Int, maxLines: Int) -> [String] {
    guard maxChars > 0, maxLines > 0 else { return [] }
    var words = text.split(whereSeparator: { $0.isWhitespace }).map(String.init)
    guard !words.isEmpty else { return [] }
    if maxLines == 1 {
        var out = ""
        for w in words {
            if out.isEmpty {
                if w.count <= maxChars {
                    out = w
                } else {
                    return [maxChars > 1 ? String(w.prefix(maxChars - 1)) + "…" : String(w.prefix(1))]
                }
            } else if out.count + 1 + w.count <= maxChars {
                out += " " + w
            } else {
                if out.count + 1 <= maxChars { return [out + "…"] }
                return [String(out.prefix(max(0, maxChars - 1))) + "…"]
            }
        }
        return [out]
    }

    var lines: [String] = []
    var cur = ""
    var idx = 0
    var truncated = false
    while idx < words.count {
        let word = words[idx]
        if cur.isEmpty {
            if word.count <= maxChars {
                cur = word
                idx += 1
            } else if lines.count + 1 < maxLines {
                lines.append(String(word.prefix(maxChars)))
                words[idx] = String(word.dropFirst(maxChars))
            } else {
                cur = maxChars > 1 ? String(word.prefix(maxChars - 1)) + "…" : String(word.prefix(1))
                idx += 1
                truncated = idx < words.count
                break
            }
        } else if cur.count + 1 + word.count <= maxChars {
            cur += " " + word
            idx += 1
        } else if lines.count + 1 < maxLines {
            lines.append(cur)
            cur = ""
        } else {
            truncated = true
            break
        }
    }
    if !cur.isEmpty {
        lines.append(cur)
    }
    if truncated, let last = lines.last, !last.hasSuffix("…") {
        if last.count + 1 <= maxChars {
            lines[lines.count - 1] = last + "…"
        } else if let sp = last.lastIndex(of: " ") {
            let trimmed = String(last[..<sp])
            lines[lines.count - 1] = String((trimmed + "…").prefix(maxChars))
        } else {
            lines[lines.count - 1] = String(last.prefix(max(0, maxChars - 1))) + "…"
        }
    }
    return Array(lines.prefix(maxLines))
}

private func textWidth(_ str: String, font: CTFont) -> Double {
    let attrs: [NSAttributedString.Key: Any] = [
        NSAttributedString.Key(kCTFontAttributeName as String): font,
    ]
    let attrStr = NSAttributedString(string: str, attributes: attrs)
    let line = CTLineCreateWithAttributedString(attrStr)
    return Double(CTLineGetTypographicBounds(line, nil, nil, nil))
}

private func drawText(
    _ ctx: CGContext,
    _ str: String,
    topX: Double,
    topY: Double,
    boxHeight: Double,
    pxH: Double,
    font: CTFont,
    color: (Double, Double, Double),
    alpha: Double = 1.0,
    maxWidth: Double? = nil
) {
    guard !str.isEmpty else { return }
    var text = str
    if let mw = maxWidth, mw > 12 {
        let curW = textWidth(text, font: font)
        if curW > mw {
            let est = max(1, min(text.count - 1, Int(Double(text.count) * (mw / curW)) + 1))
            text = String(text.prefix(est))
            while text.count > 1 && textWidth(text + "…", font: font) > mw {
                text.removeLast()
            }
            text += "…"
        }
    }
    let cgColor = CGColor(
        red: CGFloat(color.0),
        green: CGFloat(color.1),
        blue: CGFloat(color.2),
        alpha: CGFloat(alpha)
    )
    let attrs: [NSAttributedString.Key: Any] = [
        NSAttributedString.Key(kCTFontAttributeName as String): font,
        NSAttributedString.Key(kCTForegroundColorAttributeName as String): cgColor,
    ]
    let attrStr = NSAttributedString(string: text, attributes: attrs)
    let line = CTLineCreateWithAttributedString(attrStr)
    var ascent: CGFloat = 0
    var descent: CGFloat = 0
    var leading: CGFloat = 0
    _ = CTLineGetTypographicBounds(line, &ascent, &descent, &leading)
    let baseTopY = topY + (boxHeight + Double(ascent) - Double(descent)) * 0.5
    ctx.textMatrix = .identity
    ctx.textPosition = CGPoint(x: topX, y: pxH - baseTopY)
    CTLineDraw(line, ctx)
}

private func makeRoundedPath(
    x: Double,
    topY: Double,
    w: Double,
    h: Double,
    radius: Double,
    pxH: Double
) -> CGPath {
    let r = CGFloat(min(radius, min(w, h) * 0.5))
    let rect = CGRect(x: x, y: pxH - topY - h, width: w, height: h)
    return CGPath(roundedRect: rect, cornerWidth: r, cornerHeight: r, transform: nil)
}

private func fillFrostedBox(
    _ ctx: CGContext,
    path: CGPath,
    x: Double,
    topY: Double,
    w: Double,
    h: Double,
    pxH: Double,
    topRGB: (Double, Double, Double),
    botRGB: (Double, Double, Double),
    alpha: Double = 0.96
) {
    ctx.setFillColor(red: botRGB.0, green: botRGB.1, blue: botRGB.2, alpha: alpha)
    ctx.addPath(path)
    ctx.fillPath()
    ctx.saveGState()
    ctx.addPath(path)
    ctx.clip()
    ctx.setFillColor(red: topRGB.0, green: topRGB.1, blue: topRGB.2, alpha: alpha * 0.85)
    ctx.fill(CGRect(x: x, y: pxH - topY - h * 0.42, width: w, height: h * 0.42))
    ctx.restoreGState()
}

private func drawGlowOrb(
    _ ctx: CGContext,
    _ colorSpace: CGColorSpace,
    cx: Double,
    topY: Double,
    radius: Double,
    pxH: Double,
    rgb: (Double, Double, Double),
    intensity: Double = 1.0
) {
    let cgY = pxH - topY
    let r1 = radius
    let r2 = radius * 0.56
    let r3 = max(1.4, radius * 0.26)
    ctx.setFillColor(red: rgb.0, green: rgb.1, blue: rgb.2, alpha: 0.22 * intensity)
    ctx.fillEllipse(in: CGRect(x: cx - r1, y: cgY - r1, width: r1 * 2.0, height: r1 * 2.0))
    ctx.setFillColor(red: rgb.0, green: rgb.1, blue: rgb.2, alpha: 0.65 * intensity)
    ctx.fillEllipse(in: CGRect(x: cx - r2, y: cgY - r2, width: r2 * 2.0, height: r2 * 2.0))
    ctx.setFillColor(red: 1.0, green: 1.0, blue: 1.0, alpha: 0.95 * intensity)
    ctx.fillEllipse(in: CGRect(x: cx - r3, y: cgY - r3, width: r3 * 2.0, height: r3 * 2.0))
}

// MARK: - 3D Projection (Exact Parity with Python `project_3d_point`)

private func project3D(
    wx: Double,
    wy: Double,
    wz: Double,
    req: SceneRequest
) -> (Double, Double, Double)? {
    let tgt = req.target
    let tx = wx - (tgt.count > 0 ? tgt[0] : 0.0)
    let ty = wy - (tgt.count > 1 ? tgt[1] : 0.0)
    let tz = wz - (tgt.count > 2 ? tgt[2] : 0.0)

    let cy = cos(req.yaw), sy = sin(req.yaw)
    let x1 = tx * cy - tz * sy
    let z1 = tx * sy + tz * cy

    let cp = cos(req.pitch), sp = sin(req.pitch)
    let y2 = ty * cp - z1 * sp
    let z2 = ty * sp + z1 * cp

    let zCam = z2 + req.cam_dist
    if zCam <= 0.6 { return nil }

    let colsF = Double(max(48, req.cols))
    let rowsF = Double(max(14, req.rows))
    let fovScale = min(colsF * 0.52, rowsF * 1.05) * 1.25
    let aspect = 2.0
    let colF = colsF * 0.5 + (x1 * fovScale * aspect * 0.55) / zCam
    let rowF = rowsF * 0.46 + (y2 * fovScale * 0.55) / zCam

    let cellW = Double(req.px_w) / colsF
    let cellH = Double(req.px_h) / rowsF
    return (colF * cellW, rowF * cellH, zCam)
}

private func evalBezier(
    _ p0: (Double, Double),
    _ c1: (Double, Double),
    _ c2: (Double, Double),
    _ p1: (Double, Double),
    t: Double
) -> (Double, Double) {
    let u = 1.0 - t
    let uu = u * u
    let tt = t * t
    let x = uu * u * p0.0 + 3.0 * uu * t * c1.0 + 3.0 * u * tt * c2.0 + tt * t * p1.0
    let y = uu * u * p0.1 + 3.0 * uu * t * c1.1 + 3.0 * u * tt * c2.1 + tt * t * p1.1
    return (x, y)
}

// MARK: - Collision Placement

private func tryPlaceBox(
    occupied: inout [(Double, Double, Double, Double)],
    cx: Double,
    cy: Double,
    bw: Double,
    bh: Double,
    minX: Double,
    maxX: Double,
    minY: Double,
    maxY: Double,
    padX: Double,
    padY: Double
) -> (Double, Double)? {
    guard bw <= (maxX - minX), bh <= (maxY - minY) else { return nil }
    let baseX = cx - bw * 0.5
    let baseY = cy - bh * 0.5
    let offsets: [(Double, Double)] = [
        (0, 0), (0, -24), (0, 24), (-48, 0), (48, 0),
        (0, -48), (0, 48), (-82, -24), (82, -24), (-82, 24), (82, 24),
        (0, -76), (0, 76), (-118, 0), (118, 0),
    ]
    for (dx, dy) in offsets {
        let sx = max(minX, min(maxX - bw, baseX + dx))
        let sy = max(minY, min(maxY - bh, baseY + dy))
        var hits = false
        for (ox, oy, ow, oh) in occupied {
            if !(sx + bw + padX <= ox || ox + ow + padX <= sx || sy + bh + padY <= oy || oy + oh + padY <= sy) {
                hits = true
                break
            }
        }
        if !hits {
            occupied.append((sx, sy, bw, bh))
            return (sx, sy)
        }
    }
    return nil
}

// MARK: - Fast Pure-Swift PNG Encoder via Darwin zlib

private func appendU32BE(_ out: inout [UInt8], _ v: UInt32) {
    out.append(UInt8((v >> 24) & 0xFF))
    out.append(UInt8((v >> 16) & 0xFF))
    out.append(UInt8((v >> 8) & 0xFF))
    out.append(UInt8(v & 0xFF))
}

private func appendPNGChunk(_ out: inout [UInt8], type: [UInt8], payload: [UInt8]) {
    appendU32BE(&out, UInt32(payload.count))
    out.append(contentsOf: type)
    out.append(contentsOf: payload)
    var crc = zlib.crc32(0, type, uInt(type.count))
    if !payload.isEmpty {
        crc = payload.withUnsafeBufferPointer { buf in
            zlib.crc32(crc, buf.baseAddress, uInt(buf.count))
        }
    }
    appendU32BE(&out, UInt32(crc & 0xFFFF_FFFF))
}

// MARK: - Persistent Surface Cache + Fast RGB Sub-Filter PNG Encoder

final class RenderSurface {
    private var width: Int = 0
    private var height: Int = 0
    private var ctx: CGContext?
    private var backdropBytes: [UInt8] = []
    private var rawScanlines: [UInt8] = []
    private var zlibOut: [UInt8] = []
    let colorSpace = CGColorSpaceCreateDeviceRGB()

    func prepare(width w: Int, height h: Int) -> CGContext? {
        if w != width || h != height || ctx == nil {
            width = w
            height = h
            let bitmapInfo = CGBitmapInfo.byteOrder32Big.rawValue | CGImageAlphaInfo.premultipliedLast.rawValue
            guard let newCtx = CGContext(
                data: nil,
                width: w,
                height: h,
                bitsPerComponent: 8,
                bytesPerRow: w * 4,
                space: colorSpace,
                bitmapInfo: bitmapInfo
            ) else { return nil }
            newCtx.setAllowsAntialiasing(true)
            newCtx.setShouldAntialias(true)

            // Clean undithered deep obsidian-emerald backdrop + soft stepped halo (no random gradient noise)
            let wF = Double(w), hF = Double(h)
            newCtx.setFillColor(red: 0.012, green: 0.030, blue: 0.025, alpha: 1.0)
            newCtx.fill(CGRect(x: 0, y: 0, width: wF, height: hF))
            let bgCenterX = wF * 0.45
            let bgCenterY = hF * 0.52
            for (scale, alpha) in [(0.62, 0.28), (0.44, 0.30), (0.28, 0.25)] {
                let rx = wF * scale
                let ry = hF * scale
                newCtx.setFillColor(red: 0.024, green: 0.078, blue: 0.064, alpha: alpha)
                newCtx.fillEllipse(in: CGRect(x: bgCenterX - rx, y: bgCenterY - ry, width: rx * 2.0, height: ry * 2.0))
            }
            newCtx.setFillColor(red: 0.0, green: 0.0, blue: 0.0, alpha: 0.08)
            var scanY = 0.0
            while scanY < hF {
                newCtx.fill(CGRect(x: 0, y: scanY, width: wF, height: 1.0))
                scanY += 4.0
            }

            let byteCount = w * h * 4
            backdropBytes = [UInt8](repeating: 0, count: byteCount)
            if let dataPtr = newCtx.data {
                backdropBytes.withUnsafeMutableBytes { dst in
                    if let base = dst.baseAddress {
                        memcpy(base, dataPtr, byteCount)
                    }
                }
            }
            rawScanlines = [UInt8](repeating: 0, count: (1 + w * 3) * h)
            zlibOut = [UInt8](repeating: 0, count: (1 + w * 3) * h + 1024)
            ctx = newCtx
            return newCtx
        }

        if let curCtx = ctx, let dataPtr = curCtx.data {
            let byteCount = w * h * 4
            backdropBytes.withUnsafeBytes { src in
                if let base = src.baseAddress {
                    memcpy(dataPtr, base, byteCount)
                }
            }
            return curCtx
        }
        return nil
    }

    func encodeRGBPNG(pixels: UnsafePointer<UInt8>) -> Data {
        let w = width
        let h = height
        let srcStride = w * 4
        let rawStride = 1 + w * 3
        let rawCount = rawStride * h

        rawScanlines.withUnsafeMutableBytes { dstBuf in
            guard let dstBase = dstBuf.baseAddress?.assumingMemoryBound(to: UInt8.self) else { return }
            for y in 0..<h {
                let srcRow = pixels.advanced(by: y * srcStride)
                let dstRow = dstBase.advanced(by: y * rawStride)
                dstRow[0] = 0 // Filter: None (optimal for clean flat/stepped UI spans)
                var si = 0
                var di = 1
                while si < srcStride {
                    dstRow[di] = srcRow[si]
                    dstRow[di + 1] = srcRow[si + 1]
                    dstRow[di + 2] = srcRow[si + 2]
                    si += 4
                    di += 3
                }
            }
        }

        var z = z_stream()
        let initRc = deflateInit_(&z, Z_BEST_SPEED, zlibVersion(), Int32(MemoryLayout<z_stream>.size))
        guard initRc == Z_OK else { return Data() }
        defer { deflateEnd(&z) }

        let bound = Int(deflateBound(&z, uLong(rawCount)))
        if zlibOut.count < bound {
            zlibOut = [UInt8](repeating: 0, count: bound)
        }
        var compLen = 0
        let outCap = zlibOut.count
        rawScanlines.withUnsafeMutableBufferPointer { inBuf in
            zlibOut.withUnsafeMutableBufferPointer { outBuf in
                z.next_in = inBuf.baseAddress
                z.avail_in = uInt(rawCount)
                z.next_out = outBuf.baseAddress
                z.avail_out = uInt(outCap)
                _ = deflate(&z, Z_FINISH)
                compLen = outCap - Int(z.avail_out)
            }
        }

        var png = [UInt8]()
        png.reserveCapacity(64 + compLen)
        png.append(contentsOf: [0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A])

        var ihdr = [UInt8]()
        appendU32BE(&ihdr, UInt32(w))
        appendU32BE(&ihdr, UInt32(h))
        ihdr.append(contentsOf: [8, 2, 0, 0, 0]) // 8-bit RGB
        appendPNGChunk(&png, type: [0x49, 0x48, 0x44, 0x52], payload: ihdr)

        var idatChunk = [UInt8]()
        idatChunk.reserveCapacity(12 + compLen)
        let idatType: [UInt8] = [0x49, 0x44, 0x41, 0x54]
        appendU32BE(&png, UInt32(compLen))
        png.append(contentsOf: idatType)
        zlibOut.withUnsafeBufferPointer { buf in
            let ptr = buf.baseAddress!
            png.append(contentsOf: UnsafeBufferPointer(start: ptr, count: compLen))
            var crc = zlib.crc32(0, idatType, uInt(4))
            crc = zlib.crc32(crc, ptr, uInt(compLen))
            appendU32BE(&png, UInt32(crc & 0xFFFF_FFFF))
        }
        appendPNGChunk(&png, type: [0x49, 0x45, 0x4E, 0x44], payload: [])
        return Data(png)
    }
}

private func encodeKGPSequence(
    _ pngData: Data,
    cols: Int,
    rows: Int,
    imageID: Int,
    placementID: Int
) -> String {
    let b64Data = pngData.base64EncodedData()
    let total = b64Data.count
    let chunkSize = 4096
    var out = [UInt8]()
    out.reserveCapacity(total + 512)
    b64Data.withUnsafeBytes { rawBuf in
        guard let ptr = rawBuf.baseAddress?.assumingMemoryBound(to: UInt8.self) else { return }
        var offset = 0
        while offset < total {
            let end = min(total, offset + chunkSize)
            let more = end < total ? 1 : 0
            if offset == 0 {
                let hdr = "\u{1B}_Ga=T,f=100,t=d,q=2,i=\(imageID),p=\(placementID),C=1,c=\(cols),r=\(rows),m=\(more);"
                out.append(contentsOf: hdr.utf8)
            } else {
                out.append(contentsOf: "\u{1B}_Gm=\(more);".utf8)
            }
            out.append(contentsOf: UnsafeBufferPointer(start: ptr.advanced(by: offset), count: end - offset))
            out.append(contentsOf: [0x1B, 0x5C])
            offset = end
        }
    }
    return String(decoding: out, as: UTF8.self)
}

private func encodeOSC1337Sequence(_ pngData: Data, cols: Int, rows: Int) -> String {
    let b64 = pngData.base64EncodedString()
    return "\u{1B}]1337;File=name=ZGl2ZXJnZS5wbmc=;size=\(pngData.count);inline=1;width=\(max(1, cols));height=\(max(1, rows));preserveAspectRatio=0:\(b64)\u{07}"
}

// MARK: - Scene Renderer

private func renderScene(_ req: SceneRequest, fonts: FontCache, surface: RenderSurface) -> (Data, [[Any]])? {
    let pxW = max(320, req.px_w)
    let pxH = max(200, req.px_h)
    let wF = Double(pxW)
    let hF = Double(pxH)
    let colsF = Double(max(48, req.cols))
    let rowsF = Double(max(14, req.rows))
    let cellW = wF / colsF
    let cellH = hF / rowsF
    let uiScale = max(0.76, min(1.18, min(wF / 1280.0, hF / 720.0)))

    let colorSpace = surface.colorSpace
    guard let ctx = surface.prepare(width: pxW, height: pxH) else { return nil }

    // 2. Perspective 3D Floor Grid
    ctx.setLineCap(.round)
    ctx.setLineJoin(.round)
    let gridSteps = [-8.0, -4.0, 0.0, 4.0, 8.0]
    for gx in gridSteps {
        let isAxis = abs(gx) < 0.01
        if let p0 = project3D(wx: gx, wy: req.floor_y, wz: -8.0, req: req),
           let p1 = project3D(wx: gx, wy: req.floor_y, wz: 8.0, req: req)
        {
            ctx.setStrokeColor(red: 0.08, green: 0.30, blue: 0.22, alpha: isAxis ? 0.44 : 0.24)
            ctx.setLineWidth(isAxis ? 1.3 : 0.9)
            ctx.move(to: CGPoint(x: p0.0, y: hF - p0.1))
            ctx.addLine(to: CGPoint(x: p1.0, y: hF - p1.1))
            ctx.strokePath()
        }
    }
    for gz in gridSteps {
        let isAxis = abs(gz) < 0.01
        if let p0 = project3D(wx: -8.0, wy: req.floor_y, wz: gz, req: req),
           let p1 = project3D(wx: 8.0, wy: req.floor_y, wz: gz, req: req)
        {
            ctx.setStrokeColor(red: 0.08, green: 0.30, blue: 0.22, alpha: isAxis ? 0.44 : 0.24)
            ctx.setLineWidth(isAxis ? 1.3 : 0.9)
            ctx.move(to: CGPoint(x: p0.0, y: hF - p0.1))
            ctx.addLine(to: CGPoint(x: p1.0, y: hF - p1.1))
            ctx.strokePath()
        }
    }

    // 3. Project all visible nodes
    var projByID: [String: ProjectedNode] = [:]
    var minZ = Double.greatestFiniteMagnitude
    var maxZ = 0.0
    for n in req.nodes {
        if let p = project3D(wx: n.x, wy: n.y, wz: n.z, req: req) {
            let pn = ProjectedNode(node: n, px: p.0, py: p.1, zCam: p.2)
            projByID[n.id] = pn
            minZ = min(minZ, p.2)
            maxZ = max(maxZ, p.2)
        }
    }
    if minZ > maxZ { minZ = 5.0; maxZ = 14.0 }
    let zSpan = max(1.5, maxZ - minZ)

    let selectedID = req.selected_id ?? ""
    let hoveredID = req.hovered_id ?? ""
    let crownedID = req.crowned_id ?? ""
    let focusedID = (!hoveredID.isEmpty && projByID[hoveredID] != nil) ? hoveredID : selectedID
    let animPhase = req.anim_phase ?? 0.0

    // 4. Floor Pin Drop-Lines + Perspective Floor Rings
    for n in req.nodes {
        guard let pn = projByID[n.id] else { continue }
        let isFocal = (n.id == focusedID || n.id == selectedID || n.id == hoveredID || n.id == crownedID || n.id == "root")
        guard isFocal || n.status == "active" || n.status == "waiting_split" else { continue }
        guard let pf = project3D(wx: n.x, wy: req.floor_y, wz: n.z, req: req) else { continue }
        ctx.saveGState()
        ctx.setLineDash(phase: 0, lengths: [3.0, 4.0])
        ctx.setLineWidth(isFocal ? 1.2 : 0.8)
        if isFocal {
            ctx.setStrokeColor(red: 0.22, green: 0.86, blue: 0.78, alpha: 0.42)
        } else {
            ctx.setStrokeColor(red: 0.12, green: 0.44, blue: 0.34, alpha: 0.24)
        }
        ctx.move(to: CGPoint(x: pn.px, y: hF - pn.py))
        ctx.addLine(to: CGPoint(x: pf.0, y: hF - pf.1))
        ctx.strokePath()
        ctx.restoreGState()

        let rr = isFocal ? 7.0 * uiScale : 4.5 * uiScale
        let ringRect = CGRect(x: pf.0 - rr, y: hF - pf.1 - rr * 0.42, width: rr * 2.0, height: rr * 0.84)
        ctx.setStrokeColor(red: 0.22, green: 0.86, blue: 0.78, alpha: isFocal ? 0.55 : 0.25)
        ctx.setLineWidth(isFocal ? 1.4 : 0.9)
        ctx.strokeEllipse(in: ringRect)
    }

    // 5. Antialiased Neon Cubic Bezier Branches + Travelling Light Orbs
    for n in req.nodes {
        guard let pid = n.parent_id, let p0 = projByID[pid], let p1 = projByID[n.id] else { continue }
        let tName = themeNameForNode(n, focusedID: focusedID)
        let theme = makeTheme(tName)
        let isSpine = ((n.in_winning ?? false) && (p0.node.in_winning ?? false))
            || ((n.in_selected ?? false) && (p0.node.in_selected ?? false))
        let midZ = (p0.zCam + p1.zCam) * 0.5
        let depthT = max(0.0, min(1.0, (midZ - minZ) / zSpan))
        let depthFade = isSpine ? 1.0 : (1.0 - depthT * 0.58)

        let dy = p1.py - p0.py
        let c1 = (p0.px, p0.py + dy * 0.46)
        let c2 = (p1.px, p1.py - dy * 0.46)

        // Outer neon bloom pass
        ctx.setStrokeColor(red: theme.glow.0, green: theme.glow.1, blue: theme.glow.2, alpha: (isSpine ? 0.30 : 0.14) * depthFade)
        ctx.setLineWidth((isSpine ? 5.2 : 3.4) * uiScale)
        ctx.move(to: CGPoint(x: p0.px, y: hF - p0.py))
        ctx.addCurve(
            to: CGPoint(x: p1.px, y: hF - p1.py),
            control1: CGPoint(x: c1.0, y: hF - c1.1),
            control2: CGPoint(x: c2.0, y: hF - c2.1)
        )
        ctx.strokePath()

        // Inner crisp beam pass
        ctx.setStrokeColor(red: theme.border.0, green: theme.border.1, blue: theme.border.2, alpha: (isSpine ? 0.94 : 0.62) * depthFade)
        ctx.setLineWidth((isSpine ? 2.1 : 1.25) * uiScale)
        ctx.move(to: CGPoint(x: p0.px, y: hF - p0.py))
        ctx.addCurve(
            to: CGPoint(x: p1.px, y: hF - p1.py),
            control1: CGPoint(x: c1.0, y: hF - c1.1),
            control2: CGPoint(x: c2.0, y: hF - c2.1)
        )
        ctx.strokePath()

        // Travelling light pulse along active / waiting / crowned edges
        if n.status == "active" || n.status == "waiting_split" || n.status == "crowned" {
            let seed = n.id.unicodeScalars.enumerated().reduce(0) { $0 + Int($1.element.value) * ($1.offset + 1) }
            let rawU = animPhase * 0.65 + Double(seed % 100) / 100.0
            let u = rawU - floor(rawU)
            let pt = evalBezier((p0.px, p0.py), c1, c2, (p1.px, p1.py), t: u)
            let orbRGB = n.status == "crowned" ? (0.98, 0.80, 0.28) : (0.72, 1.00, 0.96)
            drawGlowOrb(ctx, colorSpace, cx: pt.0, topY: pt.1, radius: 7.5 * uiScale, pxH: hF, rgb: orbRGB, intensity: depthFade)
        }
    }

    // 6. Reserve Chrome + Inspector + Gizmo Regions Before Placing Node Cards
    let hudTopH = max(24.0, cellH * 1.08)
    let crumbBarH = max(22.0, cellH * 1.05)
    let topReserve = hudTopH + crumbBarH + 8.0 * uiScale
    let statusBarH = max(22.0, cellH * 1.02)
    let footerBarH = max(22.0, cellH * 1.08)
    let botReserve = hF - (statusBarH + footerBarH + 8.0 * uiScale)

    var occupied: [(Double, Double, Double, Double)] = []
    let showInsp = (req.show_inspector ?? true) && pxW >= 880 && pxH >= 420 && !focusedID.isEmpty && projByID[focusedID] != nil
    let inspW = min(310.0 * uiScale, max(230.0 * uiScale, wF * 0.25))
    let inspX = wF - inspW - 18.0 * uiScale
    let inspY = topReserve + 4.0 * uiScale
    let gizmoSize = 116.0 * uiScale
    let gizmoCenter = (wF - gizmoSize * 0.56 - 10.0, botReserve - gizmoSize * 0.52 - 4.0)
    if pxW >= 540 && pxH >= 320 {
        occupied.append((gizmoCenter.0 - gizmoSize * 0.54, gizmoCenter.1 - gizmoSize * 0.54, gizmoSize * 1.08, gizmoSize * 1.08))
    }

    // Build Inspector content early so we reserve its exact bounding rectangle
    var inspRect: (Double, Double, Double, Double)? = nil
    var inspNode: NodeInput? = nil
    var inspTitleLines: [String] = []
    var inspDetailLines: [String] = []
    var inspMeta = ""
    var inspBranch = ""
    if showInsp, let fn = projByID[focusedID]?.node {
        inspNode = fn
        let maxInspH = max(140.0 * uiScale, gizmoCenter.1 - gizmoSize * 0.56 - inspY - 12.0 * uiScale)
        let titleMaxChars = max(18, Int((inspW - 28.0 * uiScale) / (7.5 * uiScale)))
        let detMaxChars = max(20, Int((inspW - 28.0 * uiScale) / (6.9 * uiScale)))
        let tClean = fn.title.isEmpty ? fn.id : fn.title
        inspTitleLines = wrapWords(tClean, maxChars: titleMaxChars, maxLines: 2)
        let detRaw: String
        if fn.status == "pruned", let pr = fn.prune_reason, !pr.isEmpty {
            detRaw = "Pruned: \(pr)"
        } else if let sn = fn.snippet, !sn.isEmpty {
            detRaw = sn
        } else if let q = fn.question, !q.isEmpty {
            detRaw = q
        } else {
            detRaw = "Click card or press Enter to open branch pane."
        }
        inspDetailLines = wrapWords(detRaw, maxChars: detMaxChars, maxLines: 4)
        let agentStr = fn.agent ?? "agent"
        let turns = fn.turn_count ?? 1
        let tabStr = fn.tab_name ?? ""
        let baseM = "\(statusGlyph(fn.status)) \(fn.status) · \(agentStr) · t\(turns)"
        inspMeta = (!tabStr.isEmpty && baseM.count + tabStr.count + 3 <= detMaxChars) ? "\(baseM) · \(tabStr)" : baseM
        if let kids = fn.children, !kids.isEmpty {
            let formatted = kids.prefix(2).map { "\($0.suffix(1)):\($0)" }.joined(separator: ", ")
            inspBranch = "Branches: \(formatted)"
        } else {
            inspBranch = "Leaf · Click card to open"
        }

        let calcH = (32.0 + 18.0 + Double(inspTitleLines.count) * 17.0 + 14.0 + Double(inspDetailLines.count) * 15.0 + 24.0) * uiScale
        let finalH = min(maxInspH, max(126.0 * uiScale, calcH))
        inspRect = (inspX, inspY, inspW, finalH)
        occupied.append((inspX, inspY, inspW, finalH))
    }

    // 7. Sort Nodes (Priority Front -> Nearest zCam) & Place Tiered Cards
    var priorityIDs: [String] = []
    for special in [hoveredID, selectedID, crownedID, "root"] {
        if !special.isEmpty && projByID[special] != nil && !priorityIDs.contains(special) {
            priorityIDs.append(special)
        }
    }
    let others = projByID.values
        .filter { !priorityIDs.contains($0.node.id) }
        .sorted { $0.zCam < $1.zCam }
        .map { $0.node.id }
    let placementOrder = priorityIDs + others

    let nearThresh = max(14.2, req.cam_dist * 1.10)
    let midThresh = max(19.0, req.cam_dist * 1.48)
    let filterLower = (req.filter_query ?? "").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()

    var placedCards: [PlacedCard] = []
    for nid in placementOrder {
        guard let pn = projByID[nid] else { continue }
        let n = pn.node
        if !filterLower.isEmpty {
            let hay = "\(n.id) \(n.title) \(n.snippet ?? "") \(n.question ?? "")".lowercased()
            if !hay.contains(filterLower) { continue }
        }
        let isHovered = !hoveredID.isEmpty && nid == hoveredID
        let isSelected = !selectedID.isEmpty && nid == selectedID
        let isCrowned = n.status == "crowned" || (!crownedID.isEmpty && nid == crownedID)
        let isFocal = isHovered || isSelected || isCrowned
        let isVip = priorityIDs.contains(nid)
        let tName = themeNameForNode(n, focusedID: focusedID)

        let tiers: [Int]
        if isVip || (n.in_selected ?? false) || pn.zCam <= nearThresh {
            tiers = [0, 1, 2]
        } else if pn.zCam <= midThresh {
            tiers = [1, 2]
        } else {
            tiers = [2]
        }

        let cleanTitle = n.title.isEmpty ? n.id : n.title
        for tier in tiers {
            let wrapped: [String]
            let bw: Double
            let bh: Double
            if tier == 0 {
                let wrapCap = isFocal ? 18 : 16
                wrapped = wrapWords(cleanTitle, maxChars: wrapCap, maxLines: 2)
                let maxChars = max(wrapped.map { $0.count }.max() ?? 6, 10)
                let hdrChars = (isFocal && (n.agent ?? "").count > 0 && nid.count <= 4)
                    ? ("● [\(nid)] · \(n.agent!)").count + 6
                    : ("● [\(nid)]").count + 4
                let targetChars = max(13, min(21, max(maxChars, hdrChars)))
                bw = (Double(targetChars) * 7.6 + 34.0) * uiScale
                bh = (wrapped.count >= 2 ? 68.0 : 53.0) * uiScale
            } else if tier == 1 {
                wrapped = wrapWords(cleanTitle, maxChars: 16, maxLines: 1)
                let chars = max(wrapped.first?.count ?? 6, nid.count + 4)
                bw = (Double(min(18, chars)) * 7.2 + 30.0) * uiScale
                bh = 38.0 * uiScale
            } else {
                wrapped = []
                bw = Double(max(68, (nid.count + 5) * 8 + 18)) * uiScale
                bh = 24.0 * uiScale
            }

            if let pos = tryPlaceBox(
                occupied: &occupied,
                cx: pn.px,
                cy: pn.py,
                bw: bw,
                bh: bh,
                minX: 10.0 * uiScale,
                maxX: wF - 10.0 * uiScale,
                minY: topReserve,
                maxY: botReserve,
                padX: 12.0 * uiScale,
                padY: 8.0 * uiScale
            ) {
                placedCards.append(PlacedCard(
                    pnode: pn,
                    x: pos.0,
                    y: pos.1,
                    w: bw,
                    h: bh,
                    tier: tier,
                    themeName: tName,
                    lines: wrapped,
                    isHovered: isHovered,
                    isSelected: isSelected,
                    isCrowned: isCrowned
                ))
                break
            }
        }
    }

    // 8. Draw Node Vertex Orbs & Nudged Leader Elbows
    for card in placedCards {
        let pn = card.pnode
        let theme = makeTheme(card.themeName)
        let cardCx = card.x + card.w * 0.5
        let cardCy = card.y + card.h * 0.5
        let distSq = (pn.px - cardCx) * (pn.px - cardCx) + (pn.py - cardCy) * (pn.py - cardCy)
        if distSq > (card.w * 0.55) * (card.w * 0.55) + 256.0 {
            ctx.setStrokeColor(red: theme.border.0, green: theme.border.1, blue: theme.border.2, alpha: 0.45)
            ctx.setLineWidth(1.0 * uiScale)
            ctx.move(to: CGPoint(x: pn.px, y: hF - pn.py))
            ctx.addLine(to: CGPoint(x: cardCx, y: hF - cardCy))
            ctx.strokePath()
        }
        drawGlowOrb(ctx, colorSpace, cx: pn.px, topY: pn.py, radius: 6.5 * uiScale, pxH: hF, rgb: theme.glow, intensity: 0.9)
    }

    // 9. Paint Node Cards Back-to-Front (Hovered / Selected Last on Top)
    placedCards.sort { a, b in
        let pa = a.isHovered ? 3 : (a.isSelected ? 2 : (a.isCrowned ? 1 : 0))
        let pb = b.isHovered ? 3 : (b.isSelected ? 2 : (b.isCrowned ? 1 : 0))
        if pa != pb { return pa < pb }
        return a.pnode.zCam > b.pnode.zCam
    }

    let hdrFont = fonts.font(size: 10.6 * uiScale, bold: true)
    let bodyFont = fonts.font(size: 12.2 * uiScale, bold: false)
    let bodyBold = fonts.font(size: 12.2 * uiScale, bold: true)
    let badgeFont = fonts.font(size: 9.6 * uiScale, bold: true)

    for card in placedCards {
        let n = card.pnode.node
        let theme = makeTheme(card.themeName)
        let isFocus = card.isHovered || card.isSelected || card.isCrowned
        let radius = card.tier == 2 ? (12.0 * uiScale) : (9.0 * uiScale)

        // Multi-layer soft drop shadow
        let shadowPath = makeRoundedPath(
            x: card.x + 3.0 * uiScale,
            topY: card.y + 5.0 * uiScale,
            w: card.w,
            h: card.h,
            radius: radius,
            pxH: hF
        )
        ctx.setFillColor(red: 0.0, green: 0.0, blue: 0.0, alpha: isFocus ? 0.56 : 0.42)
        ctx.addPath(shadowPath)
        ctx.fillPath()

        if isFocus {
            let haloPath = makeRoundedPath(
                x: card.x - 2.0 * uiScale,
                topY: card.y - 2.0 * uiScale,
                w: card.w + 4.0 * uiScale,
                h: card.h + 4.0 * uiScale,
                radius: radius + 2.0,
                pxH: hF
            )
            ctx.setStrokeColor(red: theme.glow.0, green: theme.glow.1, blue: theme.glow.2, alpha: 0.28)
            ctx.setLineWidth(4.5 * uiScale)
            ctx.addPath(haloPath)
            ctx.strokePath()
        }

        // Frosted opaque interior (clean dual-zone tint without noisy gradient dithering)
        let cardPath = makeRoundedPath(x: card.x, topY: card.y, w: card.w, h: card.h, radius: radius, pxH: hF)
        fillFrostedBox(
            ctx,
            path: cardPath,
            x: card.x,
            topY: card.y,
            w: card.w,
            h: card.h,
            pxH: hF,
            topRGB: theme.fillTop,
            botRGB: theme.fillBot,
            alpha: 0.96
        )

        // Crisp left status accent bar (clipped inside card)
        if card.tier < 2 {
            ctx.saveGState()
            ctx.addPath(cardPath)
            ctx.clip()
            ctx.setFillColor(red: theme.border.0, green: theme.border.1, blue: theme.border.2, alpha: 0.90)
            ctx.fill(CGRect(x: card.x, y: hF - card.y - card.h, width: 3.5 * uiScale, height: card.h))
            ctx.restoreGState()
        }

        // Outer neon rim
        ctx.setStrokeColor(red: theme.border.0, green: theme.border.1, blue: theme.border.2, alpha: isFocus ? 0.96 : 0.78)
        ctx.setLineWidth((isFocus ? 2.0 : 1.3) * uiScale)
        ctx.addPath(cardPath)
        ctx.strokePath()

        let glyph = statusGlyph(n.status)
        if card.tier == 0 {
            let padL = card.x + 11.0 * uiScale
            let agent = (n.agent ?? "").trimmingCharacters(in: .whitespaces)
            let hdrLabel = (isFocus && !agent.isEmpty && n.id.count <= 4)
                ? "\(glyph) [\(n.id)] · \(agent)"
                : "\(glyph) [\(n.id)]"
            drawText(ctx, hdrLabel, topX: padL, topY: card.y + 5.0 * uiScale, boxHeight: 16.0 * uiScale, pxH: hF, font: hdrFont, color: theme.header, maxWidth: card.w - 24.0 * uiScale)

            let badge: String
            if card.isCrowned { badge = "CROWNED" }
            else if card.isHovered { badge = "HOVER" }
            else if card.isSelected { badge = "FOCUS" }
            else if n.status == "waiting_split" { badge = "SPLIT?" }
            else { badge = "" }
            if !badge.isEmpty {
                let bwBadge = textWidth(badge, font: badgeFont)
                let bx = card.x + card.w - bwBadge - 10.0 * uiScale
                if bx > padL + textWidth(hdrLabel, font: hdrFont) + 6.0 * uiScale {
                    drawText(ctx, badge, topX: bx, topY: card.y + 5.0 * uiScale, boxHeight: 16.0 * uiScale, pxH: hF, font: badgeFont, color: theme.meta)
                }
            }

            let lineFont = isFocus ? bodyBold : bodyFont
            for (li, lineText) in card.lines.enumerated() {
                let ly = card.y + (24.0 + Double(li) * 17.5) * uiScale
                drawText(ctx, lineText, topX: padL, topY: ly, boxHeight: 16.5 * uiScale, pxH: hF, font: lineFont, color: theme.body, maxWidth: card.w - 18.0 * uiScale)
            }
        } else if card.tier == 1 {
            let padL = card.x + 10.0 * uiScale
            drawText(ctx, "\(glyph) [\(n.id)]", topX: padL, topY: card.y + 3.5 * uiScale, boxHeight: 14.0 * uiScale, pxH: hF, font: badgeFont, color: theme.header)
            if let lineText = card.lines.first {
                drawText(ctx, lineText, topX: padL, topY: card.y + 18.0 * uiScale, boxHeight: 16.0 * uiScale, pxH: hF, font: fonts.font(size: 11.2 * uiScale, bold: false), color: theme.body, maxWidth: card.w - 16.0 * uiScale)
            }
        } else {
            drawText(ctx, "\(glyph) [\(n.id)]", topX: card.x + 9.0 * uiScale, topY: card.y + 3.0 * uiScale, boxHeight: card.h - 6.0 * uiScale, pxH: hF, font: badgeFont, color: theme.header, maxWidth: card.w - 14.0 * uiScale)
        }
    }

    // 10. Docked Right-Side Frosted Inspector Card
    if let (ix, iy, iw, ih) = inspRect, let fn = inspNode {
        let inspTheme = makeTheme(themeNameForNode(fn, focusedID: focusedID))
        let shPath = makeRoundedPath(x: ix + 4.0 * uiScale, topY: iy + 6.0 * uiScale, w: iw, h: ih, radius: 11.0 * uiScale, pxH: hF)
        ctx.setFillColor(red: 0.0, green: 0.0, blue: 0.0, alpha: 0.55)
        ctx.addPath(shPath)
        ctx.fillPath()

        let boxPath = makeRoundedPath(x: ix, topY: iy, w: iw, h: ih, radius: 11.0 * uiScale, pxH: hF)
        fillFrostedBox(
            ctx,
            path: boxPath,
            x: ix,
            topY: iy,
            w: iw,
            h: ih,
            pxH: hF,
            topRGB: (0.04, 0.09, 0.09),
            botRGB: (0.02, 0.05, 0.05),
            alpha: 0.96
        )
        ctx.setStrokeColor(red: inspTheme.border.0, green: inspTheme.border.1, blue: inspTheme.border.2, alpha: 0.85)
        ctx.setLineWidth(1.5 * uiScale)
        ctx.addPath(boxPath)
        ctx.strokePath()

        let padX = ix + 13.0 * uiScale
        let maxInW = iw - 26.0 * uiScale
        var curY = iy + 9.0 * uiScale
        drawText(ctx, "INSPECTOR · [\(fn.id)]", topX: padX, topY: curY, boxHeight: 16.0 * uiScale, pxH: hF, font: fonts.font(size: 11.0 * uiScale, bold: true), color: inspTheme.header, maxWidth: maxInW)
        curY += 18.0 * uiScale
        drawText(ctx, inspMeta, topX: padX, topY: curY, boxHeight: 14.0 * uiScale, pxH: hF, font: fonts.font(size: 10.0 * uiScale, bold: false), color: (0.50, 0.74, 0.66), maxWidth: maxInW)
        curY += 17.0 * uiScale
        for tl in inspTitleLines {
            drawText(ctx, tl, topX: padX, topY: curY, boxHeight: 17.0 * uiScale, pxH: hF, font: fonts.font(size: 12.6 * uiScale, bold: true), color: (0.93, 0.99, 0.97), maxWidth: maxInW)
            curY += 17.0 * uiScale
        }
        curY += 5.0 * uiScale
        ctx.setStrokeColor(red: inspTheme.border.0, green: inspTheme.border.1, blue: inspTheme.border.2, alpha: 0.35)
        ctx.setLineWidth(1.0)
        ctx.move(to: CGPoint(x: padX, y: hF - curY))
        ctx.addLine(to: CGPoint(x: ix + iw - 13.0 * uiScale, y: hF - curY))
        ctx.strokePath()
        curY += 7.0 * uiScale
        for dl in inspDetailLines {
            if curY + 26.0 * uiScale > iy + ih { break }
            drawText(ctx, dl, topX: padX, topY: curY, boxHeight: 15.0 * uiScale, pxH: hF, font: fonts.font(size: 10.8 * uiScale, bold: false), color: (0.81, 0.92, 0.88), maxWidth: maxInW)
            curY += 15.5 * uiScale
        }
        if iy + ih - 22.0 * uiScale >= curY {
            drawText(ctx, inspBranch, topX: padX, topY: iy + ih - 22.0 * uiScale, boxHeight: 14.0 * uiScale, pxH: hF, font: fonts.font(size: 10.0 * uiScale, bold: false), color: (0.50, 0.74, 0.66), maxWidth: maxInW)
        }
    }

    // 11. Rotating 3D XYZ Corner Gizmo
    if pxW >= 540 && pxH >= 320 {
        let gx = gizmoCenter.0
        let gyTop = gizmoCenter.1
        let gr = gizmoSize * 0.44
        let ringRect = CGRect(x: gx - gr, y: hF - gyTop - gr, width: gr * 2.0, height: gr * 2.0)
        ctx.setFillColor(red: 0.02, green: 0.06, blue: 0.05, alpha: 0.72)
        ctx.fillEllipse(in: ringRect)
        ctx.setStrokeColor(red: 0.16, green: 0.45, blue: 0.38, alpha: 0.42)
        ctx.setLineWidth(1.1 * uiScale)
        ctx.strokeEllipse(in: ringRect)

        let cy = cos(req.yaw), sy = sin(req.yaw)
        let cp = cos(req.pitch), sp = sin(req.pitch)
        let axisSpecs: [(String, Double, Double, Double, (Double, Double, Double))] = [
            ("X", 1, 0, 0, (1.00, 0.37, 0.42)),
            ("Y", 0, 1, 0, (0.22, 0.95, 0.72)),
            ("Z", 0, 0, 1, (0.28, 0.81, 1.00)),
        ]
        var axesProj: [(String, Double, Double, Double, (Double, Double, Double))] = axisSpecs.map {
            let x1 = $0.1 * cy - $0.3 * sy
            let z1 = $0.1 * sy + $0.3 * cy
            let y2 = $0.2 * cp - z1 * sp
            let z2 = $0.2 * sp + z1 * cp
            return ($0.0, x1, y2, z2, $0.4)
        }
        axesProj.sort { $0.3 > $1.3 }
        let armLen = gr * 0.68
        for (lbl, ox, oy, depth, col) in axesProj {
            let ex = gx + ox * armLen
            let eyTop = gyTop + oy * armLen
            let alpha = depth < 0 ? 0.96 : 0.65
            ctx.setStrokeColor(red: col.0, green: col.1, blue: col.2, alpha: alpha)
            ctx.setLineWidth((depth < 0 ? 2.1 : 1.5) * uiScale)
            ctx.move(to: CGPoint(x: gx, y: hF - gyTop))
            ctx.addLine(to: CGPoint(x: ex, y: hF - eyTop))
            ctx.strokePath()
            drawGlowOrb(ctx, colorSpace, cx: ex, topY: eyTop, radius: 5.0 * uiScale, pxH: hF, rgb: col, intensity: alpha)
            let lx = gx + ox * (armLen + 11.0 * uiScale) - 4.0 * uiScale
            let ly = gyTop + oy * (armLen + 11.0 * uiScale) - 7.0 * uiScale
            drawText(ctx, lbl, topX: lx, topY: ly, boxHeight: 14.0 * uiScale, pxH: hF, font: fonts.font(size: 10.5 * uiScale, bold: true), color: col, alpha: alpha)
        }
        ctx.setFillColor(red: 0.75, green: 0.96, blue: 0.90, alpha: 0.9)
        ctx.fillEllipse(in: CGRect(x: gx - 2.5, y: hF - gyTop - 2.5, width: 5.0, height: 5.0))
    }

    // 12. Top HUD Bar
    ctx.setFillColor(red: 0.03, green: 0.08, blue: 0.07, alpha: 0.96)
    ctx.fill(CGRect(x: 0, y: hF - hudTopH, width: wF, height: hudTopH))
    ctx.setStrokeColor(red: 0.14, green: 0.45, blue: 0.38, alpha: 0.55)
    ctx.setLineWidth(1.0)
    ctx.move(to: CGPoint(x: 0, y: hF - hudTopH))
    ctx.addLine(to: CGPoint(x: wF, y: hF - hudTopH))
    ctx.strokePath()

    let yawDeg = Int((req.yaw * 180.0 / .pi).rounded()) % 360
    let normYaw = yawDeg < 0 ? yawDeg + 360 : yawDeg
    let pitchDeg = Int((req.pitch * 180.0 / .pi).rounded())
    let orbitFlag = (req.auto_orbit ?? false) ? "  AUTO-ORBIT" : ""
    let filterFlag = (!(req.filter_query ?? "").isEmpty) ? "  /\(req.filter_query!)/" : ""
    let hudStr = String(
        format: "PANEMOG // DIVERGENCE [L3: HD 3D]%@  yaw=%03d°  pitch=%+02d°  zoom=%4.1f  live=%d  total=%d/%d%@",
        orbitFlag, normYaw, pitchDeg, req.cam_dist, req.live_count ?? 0, req.total_count ?? req.nodes.count, req.max_branches ?? 128, filterFlag
    )
    drawText(ctx, hudStr, topX: 12.0, topY: 1.0, boxHeight: hudTopH - 2.0, pxH: hF, font: fonts.font(size: 11.4 * uiScale, bold: true), color: (0.68, 0.94, 0.85), maxWidth: wF - 110.0)

    let hdPillW = 68.0 * uiScale
    let hdPillRect = makeRoundedPath(x: wF - hdPillW - 10.0, topY: 4.0, w: hdPillW, h: hudTopH - 8.0, radius: 5.0, pxH: hF)
    ctx.setFillColor(red: 0.05, green: 0.22, blue: 0.24, alpha: 0.95)
    ctx.addPath(hdPillRect)
    ctx.fillPath()
    ctx.setStrokeColor(red: 0.00, green: 0.95, blue: 0.92, alpha: 0.85)
    ctx.setLineWidth(1.1)
    ctx.addPath(hdPillRect)
    ctx.strokePath()
    let hdFont = fonts.font(size: 9.8 * uiScale, bold: true)
    let hdTxtW = textWidth("HD KGP", font: hdFont)
    let hdPillX = wF - hdPillW - 10.0
    drawText(ctx, "HD KGP", topX: hdPillX + (hdPillW - hdTxtW) * 0.5, topY: 4.0, boxHeight: hudTopH - 8.0, pxH: hF, font: hdFont, color: (0.00, 1.00, 0.96))

    // 13. Clickable Breadcrumb Bar + Hit Rects Construction
    ctx.setFillColor(red: 0.025, green: 0.055, blue: 0.048, alpha: 0.94)
    ctx.fill(CGRect(x: 0, y: hF - hudTopH - crumbBarH, width: wF, height: crumbBarH))
    ctx.setStrokeColor(red: 0.12, green: 0.34, blue: 0.28, alpha: 0.45)
    ctx.move(to: CGPoint(x: 0, y: hF - hudTopH - crumbBarH))
    ctx.addLine(to: CGPoint(x: wF, y: hF - hudTopH - crumbBarH))
    ctx.strokePath()

    var hitRects: [[Any]] = []
    let crumbFont = fonts.font(size: 10.5 * uiScale, bold: true)
    let hintFont = fonts.font(size: 10.2 * uiScale, bold: false)
    drawText(ctx, "PATH:", topX: 12.0, topY: hudTopH + 1.0, boxHeight: crumbBarH - 2.0, pxH: hF, font: crumbFont, color: (0.46, 0.74, 0.64))
    var cxPos = 58.0 * uiScale
    let rightHint = "[F] Frame  [i] Info  [v] ANSI  [R] Reset"
    let hintW = textWidth(rightHint, font: hintFont) + 22.0
    for (idx, cr) in (req.breadcrumbs ?? []).enumerated() {
        if idx > 0 {
            drawText(ctx, "›", topX: cxPos + 2.0, topY: hudTopH + 1.0, boxHeight: crumbBarH - 2.0, pxH: hF, font: crumbFont, color: (0.32, 0.68, 0.58))
            cxPos += 14.0 * uiScale
        }
        let seg = (cr.crowned ?? false) ? "★ \(cr.id)" : ((idx == (req.breadcrumbs?.count ?? 0) - 1 && !cr.title.isEmpty) ? "\(cr.id): \(cr.title.prefix(16))" : cr.id)
        let pw = textWidth(seg, font: crumbFont) + 14.0 * uiScale
        if cxPos + pw > wF - hintW { break }
        let pillPath = makeRoundedPath(x: cxPos, topY: hudTopH + 3.0, w: pw, h: crumbBarH - 6.0, radius: 5.0, pxH: hF)
        let isGold = cr.winning ?? false
        let isHi = cr.focused ?? false
        if isGold {
            ctx.setFillColor(red: 0.14, green: 0.11, blue: 0.03, alpha: 0.95)
            ctx.addPath(pillPath); ctx.fillPath()
            ctx.setStrokeColor(red: 0.96, green: 0.77, blue: 0.26, alpha: 0.75)
        } else if isHi {
            ctx.setFillColor(red: 0.04, green: 0.14, blue: 0.17, alpha: 0.95)
            ctx.addPath(pillPath); ctx.fillPath()
            ctx.setStrokeColor(red: 0.00, green: 0.95, blue: 0.92, alpha: 0.85)
        } else {
            ctx.setFillColor(red: 0.04, green: 0.10, blue: 0.08, alpha: 0.95)
            ctx.addPath(pillPath); ctx.fillPath()
            ctx.setStrokeColor(red: 0.18, green: 0.44, blue: 0.36, alpha: 0.65)
        }
        ctx.setLineWidth(1.0)
        ctx.addPath(pillPath); ctx.strokePath()
        let txtCol: (Double, Double, Double) = isGold ? (0.98, 0.82, 0.34) : (isHi ? (0.00, 1.00, 0.96) : (0.66, 0.90, 0.82))
        drawText(ctx, seg, topX: cxPos + 7.0 * uiScale, topY: hudTopH + 3.0, boxHeight: crumbBarH - 6.0, pxH: hF, font: crumbFont, color: txtCol)

        let c0 = max(0, Int(floor(cxPos / cellW)))
        let cwCols = max(1, Int(ceil((cxPos + pw) / cellW)) - c0)
        hitRects.append([c0, 1, cwCols, 1, cr.id])
        cxPos += pw + 4.0 * uiScale
    }
    if cxPos + 30.0 < wF - hintW {
        drawText(ctx, rightHint, topX: wF - hintW + 8.0, topY: hudTopH + 1.0, boxHeight: crumbBarH - 2.0, pxH: hF, font: hintFont, color: (0.48, 0.76, 0.66))
    }

    // 14. Bottom Info + Keycap Footer
    let statusY = hF - statusBarH - footerBarH
    ctx.setFillColor(red: 0.025, green: 0.060, blue: 0.052, alpha: 0.95)
    ctx.fill(CGRect(x: 0, y: footerBarH, width: wF, height: statusBarH))
    ctx.setFillColor(red: 0.020, green: 0.045, blue: 0.040, alpha: 0.97)
    ctx.fill(CGRect(x: 0, y: 0, width: wF, height: footerBarH))
    ctx.setStrokeColor(red: 0.12, green: 0.34, blue: 0.28, alpha: 0.48)
    ctx.move(to: CGPoint(x: 0, y: statusBarH + footerBarH))
    ctx.addLine(to: CGPoint(x: wF, y: statusBarH + footerBarH))
    ctx.strokePath()

    let infoText: String
    let infoColor: (Double, Double, Double)
    if let sb = req.status_banner, !sb.trimmingCharacters(in: .whitespaces).isEmpty {
        infoText = sb.trimmingCharacters(in: .whitespaces)
        infoColor = (0.00, 0.98, 0.94)
    } else if let fn = projByID[focusedID]?.node {
        let role = (!hoveredID.isEmpty && focusedID == hoveredID) ? "HOVERED" : "SELECTED"
        let snip = fn.snippet ?? ""
        infoText = snip.isEmpty
            ? "\(role) [\(fn.id)] (\(fn.status)): \(fn.title)"
            : "\(role) [\(fn.id)] (\(fn.status)): \(fn.title) — \(snip)"
        infoColor = fn.status == "crowned" ? (0.98, 0.80, 0.30) : (role == "HOVERED" ? (0.00, 0.98, 0.94) : (0.64, 0.88, 0.80))
    } else {
        infoText = "Drag to orbit · MMB/Shift+Drag to pan · Wheel to zoom · Hover/Click card to open"
        infoColor = (0.58, 0.84, 0.75)
    }
    drawText(ctx, infoText, topX: 12.0, topY: statusY + 1.0, boxHeight: statusBarH - 2.0, pxH: hF, font: fonts.font(size: 10.6 * uiScale, bold: true), color: infoColor, maxWidth: wF - 24.0)

    let footerY = hF - footerBarH
    let keycaps: [(String, String)] = [
        ("Drag", "Orbit"), ("MMB/Shift", "Pan"), ("Wheel", "Zoom"),
        ("F", "Frame"), ("i", "Info"), ("v", "ANSI"), ("R", "Reset"),
        ("1/2/3", "View"), ("q", "Quit"),
    ]
    let capFont = fonts.font(size: 9.8 * uiScale, bold: true)
    let lblFont = fonts.font(size: 9.8 * uiScale, bold: false)
    var fx = 10.0
    for (key, lbl) in keycaps {
        let kw = textWidth(key, font: capFont) + 10.0 * uiScale
        let lw = textWidth(lbl, font: lblFont) + 12.0 * uiScale
        if fx + kw + lw > wF - 8.0 { break }
        let kp = makeRoundedPath(x: fx, topY: footerY + 3.0, w: kw, h: footerBarH - 6.0, radius: 4.0, pxH: hF)
        ctx.setFillColor(red: 0.05, green: 0.16, blue: 0.16, alpha: 0.95)
        ctx.addPath(kp); ctx.fillPath()
        ctx.setStrokeColor(red: 0.00, green: 0.82, blue: 0.80, alpha: 0.65)
        ctx.setLineWidth(0.9)
        ctx.addPath(kp); ctx.strokePath()
        drawText(ctx, key, topX: fx + 5.0 * uiScale, topY: footerY + 3.0, boxHeight: footerBarH - 6.0, pxH: hF, font: capFont, color: (0.00, 1.00, 0.96))
        drawText(ctx, lbl, topX: fx + kw + 4.0 * uiScale, topY: footerY + 3.0, boxHeight: footerBarH - 6.0, pxH: hF, font: lblFont, color: (0.56, 0.82, 0.74))
        fx += kw + lw
    }

    // Card hit rects ordered front-to-back (matching top-most draw priority)
    for card in placedCards.reversed() {
        let c0 = max(0, Int(floor(card.x / cellW)))
        let r0 = max(2, Int(floor(card.y / cellH)))
        let c1 = min(Int(colsF), Int(ceil((card.x + card.w) / cellW)))
        let r1 = min(Int(rowsF) - 2, Int(ceil((card.y + card.h) / cellH)))
        let cw = max(1, c1 - c0)
        let ch = max(1, r1 - r0)
        hitRects.append([c0, r0, cw, ch, card.pnode.node.id])
    }

    guard let rawPtr = ctx.data?.assumingMemoryBound(to: UInt8.self) else { return nil }
    let pngData = surface.encodeRGBPNG(pixels: rawPtr)
    return (pngData, hitRects)
}

// MARK: - Persistent Stdin/Stdout Server Loop

func main() {
    let fonts = FontCache()
    let surface = RenderSurface()
    let decoder = JSONDecoder()
    while let line = readLine(strippingNewline: true) {
        let trimmed = line.trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmed.isEmpty { continue }
        guard let lineData = trimmed.data(using: .utf8),
              let req = try? decoder.decode(SceneRequest.self, from: lineData),
              let (pngData, hitRects) = renderScene(req, fonts: fonts, surface: surface)
        else {
            print("{\"ok\":false,\"error\":\"decode_or_render_failed\"}")
            fflush(stdout)
            continue
        }

        var resp: [String: Any] = [
            "ok": true,
            "hit_rects": hitRects,
            "bytes": pngData.count,
        ]
        if let outPath = req.out_png, !outPath.isEmpty {
            let url = URL(fileURLWithPath: outPath)
            do {
                try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
                try pngData.write(to: url, options: .atomic)
                resp["out_png"] = outPath
            } catch {
                resp["ok"] = false
                resp["error"] = "write_failed"
            }
        } else if let proto = req.encode_protocol, !proto.isEmpty {
            if proto == "osc1337" {
                resp["frame_seq"] = encodeOSC1337Sequence(pngData, cols: req.cols, rows: req.rows)
            } else {
                resp["frame_seq"] = encodeKGPSequence(
                    pngData,
                    cols: max(1, req.cols),
                    rows: max(1, req.rows),
                    imageID: max(1, req.image_id ?? 77),
                    placementID: max(1, req.placement_id ?? 1)
                )
            }
        } else {
            resp["png_b64"] = pngData.base64EncodedString()
        }

        if let outData = try? JSONSerialization.data(withJSONObject: resp, options: []),
           let outStr = String(data: outData, encoding: .utf8)
        {
            print(outStr)
        } else {
            print("{\"ok\":false,\"error\":\"json_encode_failed\"}")
        }
        fflush(stdout)
    }
}

main()
