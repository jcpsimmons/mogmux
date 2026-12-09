import AppKit
import CoreGraphics
import Foundation

struct PetCommand: Decodable {
    let x: Double?
    let y: Double?
    let mood: String?
    let label: String?
    let flip: Bool?
    let hide: Bool?
}

enum PetMood: String {
    case alert
    case working
    case idle
    case celebrate
}

private let palette: [Character: CGColor] = [
    "k": CGColor(srgbRed: 0.08, green: 0.06, blue: 0.15, alpha: 1.0),
    "v": CGColor(srgbRed: 0.48, green: 0.36, blue: 1.00, alpha: 1.0),
    "l": CGColor(srgbRed: 0.66, green: 0.58, blue: 1.00, alpha: 1.0),
    "w": CGColor(srgbRed: 0.95, green: 0.93, blue: 1.00, alpha: 1.0),
    "c": CGColor(srgbRed: 0.00, green: 0.96, blue: 1.00, alpha: 1.0),
    "m": CGColor(srgbRed: 1.00, green: 0.24, blue: 0.62, alpha: 1.0),
    "y": CGColor(srgbRed: 1.00, green: 0.75, blue: 0.00, alpha: 1.0),
]

private let walkFrame0: [String] = [
    "..kk........kk..",
    ".kvmk......kmvk.",
    ".kvlmk....kmlvk.",
    ".kvlvvkkkkvvlvk.",
    ".kvvvvvvvvvvvvk.",
    ".kvkcccccccckvk.",
    ".kvkcwwccwwckvk.",
    ".kvvvkkmmkkvvvk.",
    "..kkvvvvvvvvkk..",
    "...kcccccccck...",
    "kmk.kvwwwwvk....",
    "kvkkkvwwwwvk....",
    ".kk.kvvvvvvk....",
    "....kwwkkwwk....",
    "....kww..wwk....",
    "....kkk..kkk....",
]

private let walkFrame1: [String] = [
    "..kk........kk..",
    ".kvmk......kmvk.",
    ".kvlmk....kmlvk.",
    ".kvlvvkkkkvvlvk.",
    ".kvvvvvvvvvvvvk.",
    ".kvkcccccccckvk.",
    ".kvkcwwccwwckvk.",
    ".kvvvkkmmkkvvvk.",
    "..kkvvvvvvvvkk..",
    ".mk.kcccccck....",
    "kvk.kvwwwwvk....",
    ".kkkkvwwwwvk....",
    "...kkvvvvvvkk...",
    "...kwwk..kwwk...",
    "..kwwk....kwwk..",
    "..kkkk....kkkk..",
]

private let idleFrame: [String] = [
    "................",
    "................",
    "................",
    "................",
    "................",
    "..kk........kk..",
    ".kvmk......kmvk.",
    ".kvlvkkkkkkvlvk.",
    ".kvvvvvvvvvvvvk.",
    ".kvkcckkkkcckvk.",
    ".kvvvkkmmkkvvvk.",
    "..kkcccccccckk..",
    ".kkvvvvwwwwvvkk.",
    "kmkvvvvvvvvvvvvk",
    ".kkwwwwwwwwwwkk.",
    "..kkkkkkkkkkkk..",
]

private let cheerFrame: [String] = [
    "..kk........kk..",
    ".kvmk..yy..kmvk.",
    ".kvlmk....kmlvk.",
    ".kvlvvkkkkvvlvk.",
    ".kvvvvvvvvvvvvk.",
    ".kvkcccccccckvk.",
    ".kvkcwwccwwckvk.",
    ".kvvvkkmmkkvvvk.",
    "..kkcccccccckk..",
    ".kwwkvwwwwvkwwk.",
    ".kk.kvwwwwvk.kk.",
    "kmk.kvvvvvvk....",
    "kvkkkvvvvvvk....",
    ".kk.kvvkkvvk....",
    "....kww..wwk....",
    "....kkk..kkk....",
]

final class OverlayWindow: NSWindow {
    override var canBecomeKey: Bool { false }
    override var canBecomeMain: Bool { false }
}

final class PetCanvasView: NSView {
    var mood: PetMood = .idle
    var labelText: String = ""
    var flipSprite: Bool = false
    var isMoving: Bool = false
    var phase: Double = 0.0

    override var isFlipped: Bool { true }
    override var isOpaque: Bool { false }

    override func draw(_ dirtyRect: NSRect) {
        guard let ctx = NSGraphicsContext.current?.cgContext else { return }
        ctx.clear(bounds)
        ctx.setShouldAntialias(false)
        ctx.interpolationQuality = .none

        let px: CGFloat = 3.0
        let spriteSize: CGFloat = 16.0 * px
        let spriteX: CGFloat = (bounds.width - spriteSize) * 0.5
        var bobY: CGFloat = 0.0

        switch mood {
        case .working:
            bobY = CGFloat(round(sin(phase * 10.0) * 2.0))
        case .alert:
            bobY = CGFloat(round(abs(sin(phase * 8.0)) * -3.0))
        case .celebrate:
            bobY = CGFloat(round(abs(sin(phase * 9.0)) * -5.0))
        case .idle:
            bobY = CGFloat(round(sin(phase * 2.0) * 0.5))
        }

        if isMoving {
            bobY += (Int(phase * 10.0) % 2 == 0) ? -1.5 : 0.0
        }

        let spriteY: CGFloat = 24.0 + bobY

        // Soft pixel ground shadow
        ctx.setFillColor(CGColor(srgbRed: 0.04, green: 0.02, blue: 0.12, alpha: 0.42))
        ctx.fill(CGRect(x: spriteX + 10, y: 71, width: 28, height: 4))

        // Select 16x16 frame
        let frame: [String]
        if isMoving {
            frame = (Int(phase * 9.0) % 2 == 0) ? walkFrame0 : walkFrame1
        } else {
            switch mood {
            case .idle:
                frame = idleFrame
            case .celebrate:
                frame = cheerFrame
            case .alert:
                frame = (Int(phase * 6.0) % 2 == 0) ? cheerFrame : walkFrame0
            case .working:
                frame = (Int(phase * 5.0) % 2 == 0) ? walkFrame0 : walkFrame1
            }
        }

        // Draw crisp 16x16 sprite pixels
        for (rowIdx, row) in frame.enumerated() {
            for (colIdx, ch) in row.enumerated() {
                guard let color = palette[ch] else { continue }
                let drawCol = flipSprite ? (15 - colIdx) : colIdx
                let rect = CGRect(
                    x: spriteX + CGFloat(drawCol) * px,
                    y: spriteY + CGFloat(rowIdx) * px,
                    width: px,
                    height: px
                )
                ctx.setFillColor(color)
                ctx.fill(rect)
            }
        }

        drawMoodOverlay(ctx: ctx, centerX: bounds.width * 0.5, topY: max(2.0, spriteY - 20.0))
    }

    private func drawMoodOverlay(ctx: CGContext, centerX: CGFloat, topY: CGFloat) {
        switch mood {
        case .alert:
            let flashCyan = Int(phase * 4.5) % 2 == 0
            let bgColor = flashCyan
                ? CGColor(srgbRed: 0.00, green: 0.85, blue: 0.95, alpha: 0.95)
                : CGColor(srgbRed: 1.00, green: 0.72, blue: 0.00, alpha: 0.95)
            let borderColor = CGColor(srgbRed: 0.08, green: 0.06, blue: 0.15, alpha: 1.0)
            let text = labelText.isEmpty ? "!" : String(labelText.prefix(10))
            let textWidth = CGFloat(max(18, text.count * 8 + 10))
            let bx = max(2.0, min(bounds.width - textWidth - 2.0, centerX - textWidth * 0.5))
            let bubbleRect = CGRect(x: bx, y: topY, width: textWidth, height: 16.0)

            ctx.setFillColor(borderColor)
            ctx.fill(bubbleRect.insetBy(dx: -2, dy: -2))
            ctx.setFillColor(bgColor)
            ctx.fill(bubbleRect)

            // Speech bubble pointer
            ctx.setFillColor(borderColor)
            ctx.fill(CGRect(x: centerX - 3, y: topY + 16, width: 6, height: 4))
            ctx.setFillColor(bgColor)
            ctx.fill(CGRect(x: centerX - 2, y: topY + 15, width: 4, height: 3))

            drawBadgeText(text, in: bubbleRect, color: NSColor(srgbRed: 0.05, green: 0.04, blue: 0.12, alpha: 1.0))

        case .working:
            let beat = Int(phase * 4.0) % 2
            let noteColor = beat == 0
                ? CGColor(srgbRed: 0.00, green: 0.96, blue: 1.00, alpha: 0.95)
                : CGColor(srgbRed: 1.00, green: 0.24, blue: 0.62, alpha: 0.95)
            let ny = topY + CGFloat(sin(phase * 7.0) * 2.0)
            let nx = centerX + 16.0
            ctx.setFillColor(noteColor)
            ctx.fill(CGRect(x: nx, y: ny + 6, width: 4, height: 4))
            ctx.fill(CGRect(x: nx + 3, y: ny, width: 2, height: 9))
            ctx.fill(CGRect(x: nx + 3, y: ny, width: 5, height: 2))

        case .celebrate:
            let gold = CGColor(srgbRed: 1.00, green: 0.80, blue: 0.05, alpha: 1.0)
            let cyan = CGColor(srgbRed: 0.00, green: 0.96, blue: 1.00, alpha: 1.0)
            let offset = CGFloat(sin(phase * 8.0) * 3.0)
            drawPixelStar(ctx: ctx, x: centerX - 18, y: topY + 5 - offset, color: gold)
            drawPixelStar(ctx: ctx, x: centerX + 18, y: topY + 5 + offset, color: cyan)
            let label = labelText.isEmpty ? "★" : labelText
            drawBadgeText(
                label,
                in: CGRect(x: centerX - 16, y: topY - 1, width: 32, height: 16),
                color: NSColor(srgbRed: 1.00, green: 0.85, blue: 0.15, alpha: 1.0)
            )

        case .idle:
            let drift = CGFloat((phase * 14.0).truncatingRemainder(dividingBy: 12.0))
            let zColor = NSColor(srgbRed: 0.66, green: 0.58, blue: 1.00, alpha: max(0.25, 1.0 - drift / 14.0))
            drawBadgeText(
                "zZ",
                in: CGRect(x: centerX + 10, y: topY + 12 - drift, width: 24, height: 14),
                color: zColor
            )
        }
    }

    private func drawPixelStar(ctx: CGContext, x: CGFloat, y: CGFloat, color: CGColor) {
        ctx.setFillColor(color)
        ctx.fill(CGRect(x: x - 1, y: y - 4, width: 2, height: 8))
        ctx.fill(CGRect(x: x - 4, y: y - 1, width: 8, height: 2))
    }

    private func drawBadgeText(_ text: String, in rect: CGRect, color: NSColor) {
        let style = NSMutableParagraphStyle()
        style.alignment = .center
        let attrs: [NSAttributedString.Key: Any] = [
            .font: NSFont.monospacedSystemFont(ofSize: 10.5, weight: .bold),
            .foregroundColor: color,
            .paragraphStyle: style,
        ]
        (text as NSString).draw(in: rect.offsetBy(dx: 0, dy: 1), withAttributes: attrs)
    }
}

final class PetOverlayController {
    private let windowWidth: CGFloat = 96.0
    private let windowHeight: CGFloat = 76.0
    private let spriteCenterOffsetY: CGFloat = 48.0

    private let window: OverlayWindow
    private let canvas: PetCanvasView

    private var currentX: Double = 0.0
    private var currentY: Double = 0.0
    private var targetX: Double = 0.0
    private var targetY: Double = 0.0
    private var hasPosition: Bool = false
    private var isHidden: Bool = true
    private var explicitFlip: Bool? = nil
    private var tickCount: Int = 0
    private var timer: Timer?

    init() {
        let rect = NSRect(x: 0, y: 0, width: windowWidth, height: windowHeight)
        window = OverlayWindow(
            contentRect: rect,
            styleMask: .borderless,
            backing: .buffered,
            defer: false
        )
        window.isOpaque = false
        window.backgroundColor = .clear
        window.hasShadow = false
        window.ignoresMouseEvents = true
        window.level = .floating
        window.collectionBehavior = [
            .canJoinAllSpaces,
            .stationary,
            .ignoresCycle,
            .fullScreenAuxiliary,
        ]
        window.isReleasedWhenClosed = false

        canvas = PetCanvasView(frame: NSRect(x: 0, y: 0, width: windowWidth, height: windowHeight))
        window.contentView = canvas
        window.orderOut(nil)
    }

    func start() {
        timer = Timer.scheduledTimer(withTimeInterval: 1.0 / 45.0, repeats: true) { [weak self] _ in
            self?.step()
        }
        if let timer = timer {
            RunLoop.main.add(timer, forMode: .common)
        }
    }

    func apply(_ cmd: PetCommand) {
        if cmd.hide == true {
            if !isHidden {
                isHidden = true
                window.orderOut(nil)
            }
            return
        }

        if let nx = cmd.x, let ny = cmd.y, nx.isFinite, ny.isFinite {
            targetX = nx
            targetY = ny
            if !hasPosition || isHidden || hypot(targetX - currentX, targetY - currentY) > 2200.0 {
                currentX = nx
                currentY = ny
                hasPosition = true
            }
        }

        if let rawMood = cmd.mood, let parsedMood = PetMood(rawValue: rawMood) {
            canvas.mood = parsedMood
        }
        if let label = cmd.label {
            canvas.labelText = label
        }
        if let flip = cmd.flip {
            explicitFlip = flip
            canvas.flipSprite = flip
        } else {
            explicitFlip = nil
        }

        if isHidden && hasPosition {
            isHidden = false
            positionWindow(x: currentX, y: currentY)
            window.orderFrontRegardless()
            canvas.needsDisplay = true
        }
    }

    private func step() {
        guard !isHidden, hasPosition else { return }

        tickCount += 1
        canvas.phase += 1.0 / 45.0

        let dx = targetX - currentX
        let dy = targetY - currentY
        let dist = hypot(dx, dy)

        if dist > 1.0 {
            let speed = max(dist * 0.22, 4.5)
            let move = min(dist, speed)
            currentX += (dx / dist) * move
            currentY += (dy / dist) * move
            canvas.isMoving = dist > 3.5
            if abs(dx) > 3.0 {
                canvas.flipSprite = dx < 0.0
            }
            positionWindow(x: currentX, y: currentY)
            canvas.needsDisplay = true
            return
        }

        if dist > 0.0 {
            currentX = targetX
            currentY = targetY
            positionWindow(x: currentX, y: currentY)
        }

        canvas.isMoving = false
        if let flip = explicitFlip {
            canvas.flipSprite = flip
        }

        // Throttle static idle repaints to save energy; animate active states smoothly.
        if canvas.mood != .idle || (tickCount % 6 == 0) {
            canvas.needsDisplay = true
        }
    }

    private func positionWindow(x: Double, y: Double) {
        let primaryHeight = Double(NSScreen.screens.first?.frame.height ?? NSScreen.main?.frame.height ?? 1080.0)
        let originX = x - Double(windowWidth) * 0.5
        let bottomOffset = Double(windowHeight - spriteCenterOffsetY)
        let originY = primaryHeight - (y + bottomOffset)
        window.setFrameOrigin(NSPoint(x: originX, y: originY))
    }
}

private func startStdinReader(controller: PetOverlayController) {
    let queue = DispatchQueue(label: "mogmux.pet.stdin", qos: .userInteractive)
    queue.async {
        var buffer = Data()
        var chunk = [UInt8](repeating: 0, count: 4096)
        let decoder = JSONDecoder()

        while true {
            let count = Darwin.read(STDIN_FILENO, &chunk, chunk.count)
            if count > 0 {
                buffer.append(chunk, count: count)
                while let newlineIndex = buffer.firstIndex(of: 0x0A) {
                    let lineData = buffer.subdata(in: buffer.startIndex..<newlineIndex)
                    buffer.removeSubrange(buffer.startIndex...newlineIndex)
                    if lineData.isEmpty { continue }
                    if let cmd = try? decoder.decode(PetCommand.self, from: lineData) {
                        DispatchQueue.main.async {
                            controller.apply(cmd)
                        }
                    }
                }
            } else if count == 0 {
                break
            } else if errno != EINTR {
                break
            }
        }

        DispatchQueue.main.async {
            NSApplication.shared.terminate(nil)
        }
    }
}

private func installSignalHandlers() -> [DispatchSourceSignal] {
    var sources: [DispatchSourceSignal] = []
    for sig in [SIGTERM, SIGINT] {
        signal(sig, SIG_IGN)
        let src = DispatchSource.makeSignalSource(signal: sig, queue: .main)
        src.setEventHandler {
            NSApplication.shared.terminate(nil)
        }
        src.resume()
        sources.append(src)
    }
    return sources
}

let app = NSApplication.shared
app.setActivationPolicy(.accessory)

let controller = PetOverlayController()
controller.start()
let signalSources = installSignalHandlers()
_ = signalSources
startStdinReader(controller: controller)

app.run()
