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
    let trick: String?
}

struct TrailPoint {
    let x: Double
    let y: Double
    let bornAt: Double
}

enum PetMood: String {
    case alert
    case working
    case idle
    case celebrate
}

enum PetAnimation: String, CaseIterable {
    // Idle (12)
    case napCurl = "nap_curl"
    case groomPaw = "groom_paw"
    case bigStretch = "big_stretch"
    case yawnBig = "yawn_big"
    case tailSwish = "tail_swish"
    case earTwitchBlink = "ear_twitch_blink"
    case loafMode = "loaf_mode"
    case sipCoffee = "sip_coffee"
    case ramenNom = "ramen_nom"
    case synthHeadphones = "synth_headphones"
    case chaseLaser = "chase_laser"
    case butterflyWatch = "butterfly_watch"

    // Working (8)
    case laptopHack = "laptop_hack"
    case keytarShred = "keytar_shred"
    case djTurntable = "dj_turntable"
    case wizardCast = "wizard_cast"
    case skateboardOllie = "skateboard_ollie"
    case jetpackHover = "jetpack_hover"
    case meditateLevitate = "meditate_levitate"
    case juggleTokens = "juggle_tokens"

    // Alert (6)
    case flagWave = "flag_wave"
    case megaphoneShout = "megaphone_shout"
    case sirenHat = "siren_hat"
    case jumpJacks = "jump_jacks"
    case laserEyes = "laser_eyes"
    case drumRoll = "drum_roll"

    // Celebrate / Special / Locomotion (6)
    case nyanSprint = "nyan_sprint"
    case backflipSpin = "backflip_spin"
    case moonwalkGlide = "moonwalk_glide"
    case ufoAbductBeam = "ufo_abduct_beam"
    case fireworksCheer = "fireworks_cheer"
    case matrixShades = "matrix_shades"

    static let idlePool: [PetAnimation] = [
        .napCurl, .groomPaw, .bigStretch, .yawnBig, .tailSwish, .earTwitchBlink,
        .loafMode, .sipCoffee, .ramenNom, .synthHeadphones, .chaseLaser, .butterflyWatch,
    ]
    static let workingPool: [PetAnimation] = [
        .laptopHack, .keytarShred, .djTurntable, .wizardCast, .skateboardOllie,
        .jetpackHover, .meditateLevitate, .juggleTokens,
    ]
    static let alertPool: [PetAnimation] = [
        .flagWave, .megaphoneShout, .sirenHat, .jumpJacks, .laserEyes, .drumRoll,
    ]
    static let specialPool: [PetAnimation] = [
        .nyanSprint, .backflipSpin, .moonwalkGlide, .ufoAbductBeam, .fireworksCheer, .matrixShades,
    ]
}

private let palette: [Character: CGColor] = [
    "k": CGColor(srgbRed: 0.08, green: 0.06, blue: 0.15, alpha: 1.0),
    "v": CGColor(srgbRed: 0.48, green: 0.36, blue: 1.00, alpha: 1.0),
    "l": CGColor(srgbRed: 0.66, green: 0.58, blue: 1.00, alpha: 1.0),
    "w": CGColor(srgbRed: 0.95, green: 0.93, blue: 1.00, alpha: 1.0),
    "c": CGColor(srgbRed: 0.00, green: 0.96, blue: 1.00, alpha: 1.0),
    "m": CGColor(srgbRed: 1.00, green: 0.24, blue: 0.62, alpha: 1.0),
    "y": CGColor(srgbRed: 1.00, green: 0.75, blue: 0.00, alpha: 1.0),
    "r": CGColor(srgbRed: 1.00, green: 0.22, blue: 0.28, alpha: 1.0),
    "g": CGColor(srgbRed: 0.20, green: 0.96, blue: 0.56, alpha: 1.0),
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

private let sitFrame: [String] = [
    "................",
    "..kk........kk..",
    ".kvmk......kmvk.",
    ".kvlvkkkkkkvlvk.",
    ".kvvvvvvvvvvvvk.",
    ".kvkcccccccckvk.",
    ".kvkcwwccwwckvk.",
    ".kvvvkkmmkkvvvk.",
    "..kkvvvvvvvvkk..",
    "...kcccccccck...",
    "...kvwwwwwwvk...",
    "..kkvvwwwwvvkk..",
    "kmkvvvvvvvvvvk..",
    "kvkkvvwwwwvvvk..",
    ".kk.kwwkkwwkk...",
    "....kkk..kkkk...",
]

private let sitBlinkFrame: [String] = [
    "................",
    "..kk........kk..",
    ".kvmk......kmvk.",
    ".kvlvkkkkkkvlvk.",
    ".kvvvvvvvvvvvvk.",
    ".kvvvvvvvvvvvvk.",
    ".kvkcckkkkcckvk.",
    ".kvvvkkmmkkvvvk.",
    "..kkvvvvvvvvkk..",
    "...kcccccccck...",
    "...kvwwwwwwvk...",
    "..kkvvwwwwvvkk..",
    "....kvvvvvvvkk..",
    "kmk.kvwwwwvvvk..",
    ".kkkkwwkkwwkk...",
    "...kkkk..kkkk...",
]

private let groomFrame0: [String] = [
    "................",
    "..kk........kk..",
    ".kvmk......kmvk.",
    ".kvlvkkkkkkvlvk.",
    ".kvvvvvvvvvvvvk.",
    ".kvkcckkkkcckvk.",
    ".kvvvkkmmkkvvvk.",
    "..kkvvvvvvvvkk..",
    "..kwwkcccccck...",
    "..kwwkvwwwwvk...",
    "...kkvvwwwwvvk..",
    "...kvvvvvvvvvk..",
    "kmkkvwwwwwwvvk..",
    ".kk.kwwkkwwkk...",
    "....kkk..kkkk...",
    "................",
]

private let groomFrame1: [String] = [
    "................",
    "..kk........kk..",
    ".kvmk......kmvk.",
    ".kvlvkkkkkkvlvk.",
    ".kvvvkwwkkkkvvk.",
    ".kvkccwwkkcckvk.",
    ".kvvvkkmmkkvvvk.",
    "..kkvvvvvvvvkk..",
    "...kcccccccck...",
    "...kvwwwwwwvk...",
    "..kkvvwwwwvvkk..",
    "..kvvvvvvvvvvk..",
    "kmkvvwwwwwwvvk..",
    ".kk.kwwkkwwkk...",
    "....kkk..kkkk...",
    "................",
]

private let stretchFrame: [String] = [
    "................",
    "................",
    "................",
    ".............kk.",
    "............kmvk",
    ".......kk..kmvlk",
    "..kk..kmvkkvvvvk",
    ".kvmk.kvvvvvvvvk",
    ".kvlvkkvvccwwcvk",
    ".kvvvvvvvvkkmmvk",
    "..kkvvvvvvvvvvkk",
    "....kccccccck...",
    ".kkkvwwwwwwvvkk.",
    "kwwwkvvvvvvvvwwk",
    ".kkk..kkkk...kkk",
    "................",
]

private let yawnFrame: [String] = [
    "..kk........kk..",
    ".kvmk......kmvk.",
    ".kvlvkkkkkkvlvk.",
    ".kvvvvvvvvvvvvk.",
    ".kvkcckkkkcckvk.",
    ".kvvvkkrrkkvvvk.",
    ".kvvvkrmmrkvvvk.",
    "..kkvvvkkvvvkk..",
    "...kcccccccck...",
    "...kvwwwwwwvk...",
    "..kkvvwwwwvvkk..",
    "..kvvvvvvvvvvk..",
    "kmkvvwwwwwwvvk..",
    ".kk.kwwkkwwkk...",
    "....kkk..kkkk...",
    "................",
]

private let loafFrame: [String] = [
    "................",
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
    ".kcccccccccccck.",
    "kvvvvwwwwwwvvvvk",
    "kvvvvvvvvvvvvvvk",
    ".kkkkkkkkkkkkkk.",
]

private let jumpJackFrame: [String] = [
    ".kk..........kk.",
    "kvmk...yy...kmvk",
    "kvlmk......kmlvk",
    ".kvlvkkkkkkvlvk.",
    ".kvvvvvvvvvvvvk.",
    ".kvkcccccccckvk.",
    ".kvkcwwccwwckvk.",
    ".kvvvkkmmkkvvvk.",
    "kwwkcccccccckwwk",
    ".kk.kvwwwwvk.kk.",
    "....kvvvvvvk....",
    "...kwwk..kwwk...",
    "..kwwk....kwwk..",
    ".kkkk......kkkk.",
    "................",
    "................",
]

final class OverlayWindow: NSWindow {
    override var canBecomeKey: Bool { false }
    override var canBecomeMain: Bool { false }
}

final class PetCanvasView: NSView {
    var mood: PetMood = .idle
    var currentAnim: PetAnimation = .napCurl
    var labelText: String = ""
    var flipSprite: Bool = false
    var isMoving: Bool = false
    var phase: Double = 0.0
    var animElapsed: Double = 0.0
    var petScreenX: Double = 0.0
    var petScreenY: Double = 0.0
    var windowOriginTopLeftX: Double = 0.0
    var windowOriginTopLeftY: Double = 0.0
    var trail: [TrailPoint] = []
    let trailTTL: Double = 0.65

    private let rainbowBands: [(CGFloat, CGFloat, CGFloat)] = [
        (1.00, 0.18, 0.59),
        (1.00, 0.48, 0.00),
        (1.00, 0.85, 0.40),
        (0.20, 1.00, 0.53),
        (0.00, 0.96, 1.00),
        (0.61, 0.36, 1.00),
    ]

    override var isFlipped: Bool { true }
    override var isOpaque: Bool { false }

    override func draw(_ dirtyRect: NSRect) {
        guard let ctx = NSGraphicsContext.current?.cgContext else { return }
        ctx.clear(bounds)
        ctx.setShouldAntialias(false)
        ctx.interpolationQuality = .none

        let px: CGFloat = 3.0
        let spriteSize: CGFloat = 16.0 * px
        let centerX: CGFloat = CGFloat(petScreenX - windowOriginTopLeftX)
        let centerY: CGFloat = CGFloat(petScreenY - windowOriginTopLeftY)

        var dxOffset: CGFloat = 0.0
        var dyOffset: CGFloat = 0.0
        var rotAngle: CGFloat = 0.0

        switch currentAnim {
        case .jetpackHover:
            dyOffset = CGFloat(-8.0 + sin(phase * 9.0) * 4.0)
        case .meditateLevitate:
            dyOffset = CGFloat(-10.0 + sin(phase * 4.5) * 4.5)
        case .ufoAbductBeam:
            dyOffset = CGFloat(-12.0 * abs(sin(animElapsed * 1.4)) + sin(phase * 8.0) * 2.0)
        case .backflipSpin:
            let p = (animElapsed * 1.6).truncatingRemainder(dividingBy: 1.0)
            dyOffset = CGFloat(-22.0 * sin(p * .pi))
            rotAngle = CGFloat(p * Double.pi * 2.0)
        case .skateboardOllie:
            let p = (animElapsed * 1.3).truncatingRemainder(dividingBy: 1.0)
            let hop = p < 0.45 ? sin((p / 0.45) * .pi) : 0.0
            dyOffset = CGFloat(-16.0 * hop - 5.0)
            dxOffset = CGFloat(sin(phase * 3.0) * 4.0)
        case .jumpJacks:
            dyOffset = CGFloat(-7.0 * abs(sin(phase * 9.0)))
        case .chaseLaser:
            dxOffset = CGFloat(sin(phase * 5.0) * 14.0)
            dyOffset = CGFloat(abs(cos(phase * 5.0)) * -4.0)
        case .moonwalkGlide:
            dxOffset = CGFloat(sin(phase * 4.0) * 10.0)
        case .bigStretch:
            dyOffset = 1.0
        default:
            if isMoving {
                dyOffset = (Int(phase * 10.0) % 2 == 0) ? -1.5 : 0.0
            } else if mood == .working {
                dyOffset = CGFloat(round(sin(phase * 10.0) * 1.5))
            } else if mood == .alert {
                dyOffset = CGFloat(round(abs(sin(phase * 8.0)) * -3.0))
            } else if mood == .celebrate {
                dyOffset = CGFloat(round(abs(sin(phase * 9.0)) * -4.0))
            }
        }

        let drawCenterX = centerX + dxOffset
        let drawCenterY = centerY + dyOffset
        let spriteX: CGFloat = drawCenterX - spriteSize * 0.5
        let spriteY: CGFloat = drawCenterY - spriteSize * 0.5

        // Draw rainbow ribbon behind sprite when moving or running sprint tricks
        drawRainbowTrail(ctx: ctx)

        // Ground shadow (shrinks when levitating / jumping)
        let shadowScale = max(0.35, 1.0 - abs(dyOffset) / 30.0)
        let shadowW = 28.0 * shadowScale
        ctx.setFillColor(CGColor(srgbRed: 0.04, green: 0.02, blue: 0.12, alpha: 0.42 * shadowScale))
        ctx.fill(CGRect(x: drawCenterX - shadowW * 0.5, y: centerY + 23.0, width: shadowW, height: 4.0))

        // Background props drawn behind sprite
        drawBehindProps(ctx: ctx, cx: drawCenterX, cy: drawCenterY, spriteY: spriteY)

        // Choose sprite frame + draw pixels (with optional flip/rotation for backflip)
        let frame = selectSpriteFrame()
        ctx.saveGState()
        if abs(rotAngle) > 0.01 {
            ctx.translateBy(x: drawCenterX, y: drawCenterY)
            ctx.rotate(by: flipSprite ? -rotAngle : rotAngle)
            ctx.translateBy(x: -drawCenterX, y: -drawCenterY)
        }
        drawSprite(ctx: ctx, frame: frame, spriteX: spriteX, spriteY: spriteY, px: px)
        ctx.restoreGState()

        // Foreground props, particles, beams & mood badges
        drawFrontProps(ctx: ctx, cx: drawCenterX, cy: drawCenterY, spriteX: spriteX, spriteY: spriteY, px: px)
        drawMoodOverlay(ctx: ctx, centerX: drawCenterX, topY: max(4.0, spriteY - 34.0))
    }

    private func selectSpriteFrame() -> [String] {
        if isMoving {
            return (Int(phase * 9.0) % 2 == 0) ? walkFrame0 : walkFrame1
        }
        switch currentAnim {
        case .napCurl:
            return idleFrame
        case .loafMode:
            return loafFrame
        case .groomPaw:
            return (Int(phase * 4.0) % 2 == 0) ? groomFrame0 : groomFrame1
        case .bigStretch:
            return stretchFrame
        case .yawnBig:
            return ((Int(phase * 2.0) % 2) == 0) ? yawnFrame : sitBlinkFrame
        case .tailSwish, .earTwitchBlink:
            return ((Int(phase * 3.5) % 4) == 0) ? sitBlinkFrame : sitFrame
        case .sipCoffee, .ramenNom, .synthHeadphones, .butterflyWatch, .laptopHack, .keytarShred, .djTurntable, .wizardCast, .meditateLevitate, .juggleTokens, .drumRoll, .sirenHat, .matrixShades:
            return (Int(phase * 4.0) % 2 == 0) ? sitFrame : sitBlinkFrame
        case .chaseLaser, .nyanSprint, .moonwalkGlide:
            return (Int(phase * 9.0) % 2 == 0) ? walkFrame0 : walkFrame1
        case .skateboardOllie, .jetpackHover, .ufoAbductBeam, .backflipSpin, .fireworksCheer, .flagWave, .megaphoneShout:
            return cheerFrame
        case .jumpJacks:
            return (Int(phase * 8.0) % 2 == 0) ? jumpJackFrame : sitFrame
        case .laserEyes:
            return cheerFrame
        }
    }

    private func drawSprite(ctx: CGContext, frame: [String], spriteX: CGFloat, spriteY: CGFloat, px: CGFloat) {
        let shouldFlip = (currentAnim == .moonwalkGlide) ? !flipSprite : flipSprite
        for (rowIdx, row) in frame.enumerated() {
            for (colIdx, ch) in row.enumerated() {
                guard let color = palette[ch] else { continue }
                let drawCol = shouldFlip ? (15 - colIdx) : colIdx
                ctx.setFillColor(color)
                ctx.fill(CGRect(x: spriteX + CGFloat(drawCol) * px, y: spriteY + CGFloat(rowIdx) * px, width: px, height: px))
            }
        }
    }

    private func drawRainbowTrail(ctx: CGContext) {
        guard !trail.isEmpty else { return }
        let bandH: CGFloat = 4.0
        let totalH: CGFloat = bandH * CGFloat(rainbowBands.count)
        let blockW: CGFloat = 6.0

        for (idx, pt) in trail.enumerated() {
            let age = phase - pt.bornAt
            if age >= trailTTL { continue }
            let life = max(0.0, min(1.0, 1.0 - age / trailTTL))
            let alpha = CGFloat(0.90 * life)
            let stepWave: CGFloat = ((idx / 2 + Int(phase * 12.0)) % 2 == 0) ? 0.0 : 2.5
            let localX = CGFloat(pt.x - windowOriginTopLeftX) - blockW * 0.5
            let localTopY = CGFloat(pt.y - windowOriginTopLeftY) - totalH * 0.5 + stepWave

            for (bIdx, rgb) in rainbowBands.enumerated() {
                ctx.setFillColor(CGColor(srgbRed: rgb.0, green: rgb.1, blue: rgb.2, alpha: alpha))
                ctx.fill(CGRect(x: localX, y: localTopY + CGFloat(bIdx) * bandH, width: blockW, height: bandH))
            }

            if idx % 5 == 0 {
                let tw = (idx + Int(phase * 15.0)) % 3
                let sx = localX + (tw == 0 ? 1.0 : -1.0)
                let sy = (tw == 1) ? (localTopY - 5.0) : (localTopY + totalH + 3.0)
                let sColor = tw == 0
                    ? CGColor(srgbRed: 1.0, green: 1.0, blue: 1.0, alpha: alpha)
                    : (tw == 1
                        ? CGColor(srgbRed: 0.0, green: 0.96, blue: 1.0, alpha: alpha)
                        : CGColor(srgbRed: 1.0, green: 0.85, blue: 0.40, alpha: alpha))
                ctx.setFillColor(sColor)
                ctx.fill(CGRect(x: sx, y: sy, width: 3.0, height: 3.0))
            }
        }
    }

    private func drawBehindProps(ctx: CGContext, cx: CGFloat, cy: CGFloat, spriteY: CGFloat) {
        switch currentAnim {
        case .jetpackHover:
            // Dual thruster pack + flickering plasma jet
            let dir: CGFloat = flipSprite ? 1.0 : -1.0
            let jx = cx + dir * 18.0
            ctx.setFillColor(CGColor(srgbRed: 0.35, green: 0.42, blue: 0.55, alpha: 1.0))
            ctx.fill(CGRect(x: jx - 5, y: cy - 4, width: 10, height: 18))
            let flameH = CGFloat(10.0 + abs(sin(phase * 28.0)) * 10.0)
            ctx.setFillColor(CGColor(srgbRed: 1.0, green: 0.48, blue: 0.0, alpha: 0.95))
            ctx.fill(CGRect(x: jx - 4, y: cy + 14, width: 8, height: flameH))
            ctx.setFillColor(CGColor(srgbRed: 1.0, green: 0.92, blue: 0.45, alpha: 1.0))
            ctx.fill(CGRect(x: jx - 2, y: cy + 14, width: 4, height: flameH * 0.55))

        case .meditateLevitate:
            // Glowing Synthworld chakra rings underneath
            for i in 0..<2 {
                let rW = CGFloat(34 - i * 10)
                let ry = cy + 26 + CGFloat(i * 6) + CGFloat(sin(phase * 6.0 + Double(i)) * 1.5)
                ctx.setFillColor(CGColor(srgbRed: 0.0, green: 0.96, blue: 1.0, alpha: 0.65 - CGFloat(i) * 0.2))
                ctx.fill(CGRect(x: cx - rW * 0.5, y: ry, width: rW, height: 2.5))
            }

        case .ufoAbductBeam:
            // Pixel UFO saucer + translucent tractor beam above
            let ux = cx + CGFloat(sin(phase * 3.0) * 3.0)
            let uy = max(6.0, spriteY - 30.0)
            ctx.setFillColor(CGColor(srgbRed: 0.20, green: 0.96, blue: 0.65, alpha: 0.22))
            ctx.fill(CGRect(x: ux - 18, y: uy + 10, width: 36, height: max(20.0, cy - uy + 14)))
            ctx.setFillColor(CGColor(srgbRed: 0.00, green: 0.96, blue: 1.00, alpha: 0.95))
            ctx.fill(CGRect(x: ux - 8, y: uy, width: 16, height: 6))
            ctx.setFillColor(CGColor(srgbRed: 0.55, green: 0.60, blue: 0.72, alpha: 1.0))
            ctx.fill(CGRect(x: ux - 16, y: uy + 5, width: 32, height: 6))
            let blink = Int(phase * 8.0) % 2 == 0
            ctx.setFillColor(blink ? CGColor(srgbRed: 1.0, green: 0.24, blue: 0.62, alpha: 1.0) : CGColor(srgbRed: 1.0, green: 0.85, blue: 0.0, alpha: 1.0))
            ctx.fill(CGRect(x: ux - 11, y: uy + 7, width: 4, height: 2))
            ctx.fill(CGRect(x: ux - 2, y: uy + 7, width: 4, height: 2))
            ctx.fill(CGRect(x: ux + 7, y: uy + 7, width: 4, height: 2))

        default:
            break
        }
    }

    private func drawFrontProps(ctx: CGContext, cx: CGFloat, cy: CGFloat, spriteX: CGFloat, spriteY: CGFloat, px: CGFloat) {
        let dir: CGFloat = flipSprite ? -1.0 : 1.0
        switch currentAnim {
        case .sipCoffee:
            // Steaming synthwave mug
            let mx = cx + dir * 18.0
            let my = cy + 6.0
            ctx.setFillColor(CGColor(srgbRed: 0.95, green: 0.95, blue: 1.0, alpha: 1.0))
            ctx.fill(CGRect(x: mx - 5, y: my, width: 10, height: 11))
            ctx.setFillColor(CGColor(srgbRed: 1.0, green: 0.24, blue: 0.62, alpha: 1.0))
            ctx.fill(CGRect(x: mx - 5, y: my + 3, width: 10, height: 3))
            let sOff = CGFloat((phase * 10.0).truncatingRemainder(dividingBy: 8.0))
            ctx.setFillColor(CGColor(srgbRed: 0.85, green: 0.95, blue: 1.0, alpha: max(0.2, 0.9 - sOff / 9.0)))
            ctx.fill(CGRect(x: mx - 2, y: my - 4 - sOff, width: 2, height: 4))
            ctx.fill(CGRect(x: mx + 2, y: my - 6 - sOff, width: 2, height: 4))

        case .ramenNom:
            // Neon noodle bowl + animated chopsticks
            let rx = cx + dir * 16.0
            let ry = cy + 8.0
            ctx.setFillColor(CGColor(srgbRed: 1.0, green: 0.24, blue: 0.62, alpha: 1.0))
            ctx.fill(CGRect(x: rx - 8, y: ry + 4, width: 16, height: 8))
            ctx.setFillColor(CGColor(srgbRed: 1.0, green: 0.85, blue: 0.35, alpha: 1.0))
            ctx.fill(CGRect(x: rx - 6, y: ry + 1, width: 12, height: 4))
            let chopY = CGFloat(sin(phase * 10.0) * 2.5)
            ctx.setFillColor(CGColor(srgbRed: 0.0, green: 0.96, blue: 1.0, alpha: 1.0))
            ctx.fill(CGRect(x: rx - 4, y: ry - 4 + chopY, width: 12, height: 2))

        case .synthHeadphones:
            // Cyan glowing headband + earcups + pulsing note
            ctx.setFillColor(CGColor(srgbRed: 0.0, green: 0.96, blue: 1.0, alpha: 1.0))
            ctx.fill(CGRect(x: spriteX + 8, y: spriteY + 1, width: 32, height: 3))
            ctx.fill(CGRect(x: spriteX + 2, y: spriteY + 10, width: 5, height: 11))
            ctx.fill(CGRect(x: spriteX + 41, y: spriteY + 10, width: 5, height: 11))
            ctx.setFillColor(CGColor(srgbRed: 1.0, green: 0.24, blue: 0.62, alpha: 1.0))
            ctx.fill(CGRect(x: spriteX + 3, y: spriteY + 12, width: 3, height: 7))
            ctx.fill(CGRect(x: spriteX + 42, y: spriteY + 12, width: 3, height: 7))

        case .chaseLaser:
            // Bouncing red laser pointer dot in front
            let lx = cx + dir * (26.0 + CGFloat(sin(phase * 12.0) * 6.0))
            let ly = cy + 16.0
            ctx.setFillColor(CGColor(srgbRed: 1.0, green: 0.15, blue: 0.25, alpha: 0.45))
            ctx.fill(CGRect(x: lx - 4, y: ly - 4, width: 8, height: 8))
            ctx.setFillColor(CGColor(srgbRed: 1.0, green: 0.35, blue: 0.45, alpha: 1.0))
            ctx.fill(CGRect(x: lx - 2, y: ly - 2, width: 4, height: 4))

        case .butterflyWatch:
            // Orbiting synth butterfly above
            let bx = cx + CGFloat(sin(phase * 3.5) * 18.0)
            let by = spriteY - 8.0 + CGFloat(cos(phase * 7.0) * 5.0)
            let wingW: CGFloat = (Int(phase * 12.0) % 2 == 0) ? 4.0 : 2.0
            ctx.setFillColor(CGColor(srgbRed: 1.0, green: 0.85, blue: 0.25, alpha: 0.95))
            ctx.fill(CGRect(x: bx - wingW - 1, y: by, width: wingW, height: 4))
            ctx.fill(CGRect(x: bx + 1, y: by, width: wingW, height: 4))
            ctx.setFillColor(CGColor(srgbRed: 1.0, green: 1.0, blue: 1.0, alpha: 1.0))
            ctx.fill(CGRect(x: bx - 1, y: by, width: 2, height: 5))

        case .laptopHack:
            // Tiny glowing cyber-laptop + flying green/cyan code pixels
            let kx = cx + dir * 16.0
            let ky = cy + 8.0
            ctx.setFillColor(CGColor(srgbRed: 0.12, green: 0.16, blue: 0.28, alpha: 1.0))
            ctx.fill(CGRect(x: kx - 8, y: ky + 6, width: 16, height: 4))
            ctx.fill(CGRect(x: kx - 7, y: ky - 3, width: 14, height: 9))
            ctx.setFillColor(CGColor(srgbRed: 0.0, green: 0.96, blue: 1.0, alpha: 0.95))
            ctx.fill(CGRect(x: kx - 5, y: ky - 1, width: 10, height: 5))
            let bOff = CGFloat((phase * 16.0).truncatingRemainder(dividingBy: 14.0))
            ctx.setFillColor(CGColor(srgbRed: 0.20, green: 1.0, blue: 0.55, alpha: max(0.2, 1.0 - bOff / 15.0)))
            ctx.fill(CGRect(x: kx - 3, y: ky - 6 - bOff, width: 3, height: 3))
            ctx.fill(CGRect(x: kx + 2, y: ky - 9 - bOff, width: 3, height: 3))

        case .keytarShred:
            // Slung Synthworld pixel keytar across body
            let gx = cx - 14.0
            let gy = cy + 6.0
            ctx.setFillColor(CGColor(srgbRed: 1.0, green: 0.24, blue: 0.62, alpha: 1.0))
            ctx.fill(CGRect(x: gx, y: gy, width: 22, height: 7))
            ctx.setFillColor(CGColor(srgbRed: 0.95, green: 0.95, blue: 1.0, alpha: 1.0))
            ctx.fill(CGRect(x: gx + 3, y: gy + 2, width: 12, height: 3))
            ctx.setFillColor(CGColor(srgbRed: 0.0, green: 0.96, blue: 1.0, alpha: 1.0))
            ctx.fill(CGRect(x: gx + 20, y: gy + 1, width: 9, height: 3))

        case .djTurntable:
            // Mini turntable deck + dancing neon VU meters
            let dx = cx - 18.0
            let dy = cy + 11.0
            ctx.setFillColor(CGColor(srgbRed: 0.14, green: 0.12, blue: 0.24, alpha: 1.0))
            ctx.fill(CGRect(x: dx, y: dy, width: 36, height: 10))
            ctx.setFillColor(CGColor(srgbRed: 0.0, green: 0.96, blue: 1.0, alpha: 1.0))
            ctx.fill(CGRect(x: dx + 4, y: dy + 2, width: 8, height: 6))
            ctx.fill(CGRect(x: dx + 24, y: dy + 2, width: 8, height: 6))
            for b in 0..<3 {
                let bh = CGFloat(3.0 + abs(sin(phase * 14.0 + Double(b) * 1.3)) * 8.0)
                ctx.setFillColor(b == 1 ? CGColor(srgbRed: 1.0, green: 0.24, blue: 0.62, alpha: 1.0) : CGColor(srgbRed: 1.0, green: 0.85, blue: 0.0, alpha: 1.0))
                ctx.fill(CGRect(x: dx + 14 + CGFloat(b) * 3, y: dy - bh, width: 2, height: bh))
            }

        case .wizardCast:
            // Pixel wizard hat + glowing floating spell orb
            ctx.setFillColor(CGColor(srgbRed: 0.48, green: 0.30, blue: 1.0, alpha: 1.0))
            ctx.fill(CGRect(x: cx - 14, y: spriteY - 2, width: 28, height: 4))
            ctx.fill(CGRect(x: cx - 9, y: spriteY - 9, width: 18, height: 7))
            ctx.fill(CGRect(x: cx - 4, y: spriteY - 15, width: 8, height: 6))
            ctx.setFillColor(CGColor(srgbRed: 1.0, green: 0.85, blue: 0.2, alpha: 1.0))
            ctx.fill(CGRect(x: cx - 9, y: spriteY - 4, width: 18, height: 2))
            let ox = cx + dir * 22.0 + CGFloat(cos(phase * 6.0) * 3.0)
            let oy = cy + CGFloat(sin(phase * 6.0) * 5.0)
            ctx.setFillColor(CGColor(srgbRed: 0.0, green: 0.96, blue: 1.0, alpha: 0.95))
            ctx.fill(CGRect(x: ox - 3, y: oy - 3, width: 6, height: 6))

        case .skateboardOllie:
            // Neon skateboard under paws
            let sx = cx - 16.0
            let sy = spriteY + 46.0
            ctx.setFillColor(CGColor(srgbRed: 1.0, green: 0.24, blue: 0.62, alpha: 1.0))
            ctx.fill(CGRect(x: sx, y: sy, width: 32, height: 4))
            ctx.setFillColor(CGColor(srgbRed: 0.0, green: 0.96, blue: 1.0, alpha: 1.0))
            ctx.fill(CGRect(x: sx + 4, y: sy + 4, width: 5, height: 4))
            ctx.fill(CGRect(x: sx + 23, y: sy + 4, width: 5, height: 4))

        case .juggleTokens:
            // Three orbiting RGB token spheres overhead
            let cols: [CGColor] = [
                CGColor(srgbRed: 0.0, green: 0.96, blue: 1.0, alpha: 1.0),
                CGColor(srgbRed: 1.0, green: 0.24, blue: 0.62, alpha: 1.0),
                CGColor(srgbRed: 1.0, green: 0.82, blue: 0.1, alpha: 1.0),
            ]
            for (i, c) in cols.enumerated() {
                let a = phase * 5.5 + Double(i) * (2.0 * Double.pi / 3.0)
                let tx = cx + CGFloat(cos(a) * 18.0)
                let ty = spriteY - 6.0 + CGFloat(sin(a) * 9.0)
                ctx.setFillColor(c)
                ctx.fill(CGRect(x: tx - 3, y: ty - 3, width: 6, height: 6))
            }

        case .flagWave:
            // Waving alert semaphore pennant
            let fx = cx + dir * 20.0
            let fy = spriteY + 4.0
            ctx.setFillColor(CGColor(srgbRed: 0.92, green: 0.94, blue: 1.0, alpha: 1.0))
            ctx.fill(CGRect(x: fx, y: fy - 10, width: 2, height: 26))
            let wave = (Int(phase * 10.0) % 2 == 0) ? CGFloat(0.0) : CGFloat(2.0)
            ctx.setFillColor(CGColor(srgbRed: 1.0, green: 0.72, blue: 0.0, alpha: 1.0))
            ctx.fill(CGRect(x: fx + 2, y: fy - 10 + wave, width: 12, height: 8))

        case .megaphoneShout:
            // Pixel megaphone + expanding cyan shockwaves
            let mx = cx + dir * 18.0
            let my = cy - 4.0
            ctx.setFillColor(CGColor(srgbRed: 1.0, green: 0.30, blue: 0.45, alpha: 1.0))
            ctx.fill(CGRect(x: mx - 4, y: my, width: 10, height: 6))
            let ringShift = CGFloat((phase * 18.0).truncatingRemainder(dividingBy: 12.0))
            ctx.setFillColor(CGColor(srgbRed: 0.0, green: 0.96, blue: 1.0, alpha: max(0.2, 1.0 - ringShift / 13.0)))
            ctx.fill(CGRect(x: mx + dir * (10.0 + ringShift), y: my - 4, width: 3, height: 14))

        case .sirenHat:
            // Flashing red/blue synth beacon on head
            let redActive = Int(phase * 10.0) % 2 == 0
            ctx.setFillColor(CGColor(srgbRed: 0.25, green: 0.28, blue: 0.38, alpha: 1.0))
            ctx.fill(CGRect(x: cx - 7, y: spriteY - 2, width: 14, height: 3))
            ctx.setFillColor(redActive ? CGColor(srgbRed: 1.0, green: 0.2, blue: 0.28, alpha: 1.0) : CGColor(srgbRed: 0.0, green: 0.92, blue: 1.0, alpha: 1.0))
            ctx.fill(CGRect(x: cx - 5, y: spriteY - 8, width: 10, height: 6))

        case .laserEyes:
            // Twin neon laser beams firing forward from eye rows!
            let eyeY = spriteY + 6.0 * px
            let beamLen: CGFloat = 40.0
            let bx = flipSprite ? (cx - beamLen - 6.0) : (cx + 6.0)
            ctx.setFillColor(CGColor(srgbRed: 1.0, green: 0.15, blue: 0.45, alpha: 0.95))
            ctx.fill(CGRect(x: bx, y: eyeY, width: beamLen, height: 3.0))
            ctx.setFillColor(CGColor(srgbRed: 1.0, green: 0.95, blue: 0.60, alpha: 1.0))
            ctx.fill(CGRect(x: bx, y: eyeY + 1.0, width: beamLen, height: 1.5))

        case .drumRoll:
            // Arcade snare drum in front + animated drumsticks
            let dy = cy + 12.0
            ctx.setFillColor(CGColor(srgbRed: 0.95, green: 0.25, blue: 0.55, alpha: 1.0))
            ctx.fill(CGRect(x: cx - 10, y: dy, width: 20, height: 9))
            ctx.setFillColor(CGColor(srgbRed: 0.95, green: 0.95, blue: 1.0, alpha: 1.0))
            ctx.fill(CGRect(x: cx - 10, y: dy, width: 20, height: 3))
            let hitL = (Int(phase * 16.0) % 2 == 0) ? CGFloat(-3.0) : CGFloat(1.0)
            ctx.setFillColor(CGColor(srgbRed: 1.0, green: 0.85, blue: 0.25, alpha: 1.0))
            ctx.fill(CGRect(x: cx - 6, y: dy - 4 + hitL, width: 3, height: 5))
            ctx.fill(CGRect(x: cx + 3, y: dy - 4 - hitL, width: 3, height: 5))

        case .fireworksCheer:
            // Bursting pixel firework sparks around head
            let fColors: [CGColor] = [
                CGColor(srgbRed: 1.0, green: 0.24, blue: 0.62, alpha: 1.0),
                CGColor(srgbRed: 0.0, green: 0.96, blue: 1.0, alpha: 1.0),
                CGColor(srgbRed: 1.0, green: 0.85, blue: 0.20, alpha: 1.0),
            ]
            let rad = CGFloat((phase * 28.0).truncatingRemainder(dividingBy: 20.0)) + 4.0
            let bx = cx - 16.0
            let by = spriteY - 8.0
            for (i, c) in fColors.enumerated() {
                let a = Double(i) * 2.1 + phase * 3.0
                let sx = bx + CGFloat(cos(a)) * rad
                let sy = by + CGFloat(sin(a)) * rad
                ctx.setFillColor(c)
                ctx.fill(CGRect(x: sx, y: sy, width: 3, height: 3))
                ctx.fill(CGRect(x: cx + 16.0 - CGFloat(cos(a)) * rad, y: by + CGFloat(sin(a)) * rad, width: 3, height: 3))
            }

        case .matrixShades:
            // Dropping "deal with it" pixel sunglasses with crisp white glint
            let drop = CGFloat(min(1.0, animElapsed * 1.8))
            let targetY = spriteY + 5.5 * px
            let gy = spriteY - 12.0 + (targetY - (spriteY - 12.0)) * drop
            ctx.setFillColor(CGColor(srgbRed: 0.05, green: 0.05, blue: 0.09, alpha: 1.0))
            ctx.fill(CGRect(x: cx - 15, y: gy, width: 30, height: 6))
            ctx.fill(CGRect(x: cx - 14, y: gy + 6, width: 10, height: 3))
            ctx.fill(CGRect(x: cx + 4, y: gy + 6, width: 10, height: 3))
            if drop >= 1.0 {
                ctx.setFillColor(CGColor(srgbRed: 1.0, green: 1.0, blue: 1.0, alpha: 0.95))
                ctx.fill(CGRect(x: cx - 11, y: gy + 2, width: 4, height: 2))
                ctx.fill(CGRect(x: cx + 7, y: gy + 2, width: 4, height: 2))
            }

        default:
            break
        }
    }

    private static var badgeFontCache: [CGFloat: NSFont] = [:]

    private static func resolveBadgeFont(size: CGFloat) -> NSFont {
        if let cached = badgeFontCache[size] {
            return cached
        }
        let candidateNames = [
            "BigBlueTerm437NFM",
            "BigBlueTerm437NerdFontMono-Regular",
            "BigBlueTerm437NF",
            "BigBlueTerm437NerdFont-Regular",
            "BigBlueTerm437",
            "BigBlueTermPlusNFM",
            "BigBlueTermPlusNerdFontMono-Regular",
        ]
        for name in candidateNames {
            if let font = NSFont(name: name, size: size) {
                badgeFontCache[size] = font
                return font
            }
        }
        let families = NSFontManager.shared.availableFontFamilies
            .filter { $0.lowercased().contains("bigblueterm437") }
            .sorted { lhs, rhs in
                let lMono = lhs.lowercased().contains("mono") ? 0 : 1
                let rMono = rhs.lowercased().contains("mono") ? 0 : 1
                return lMono < rMono
            }
        for fam in families {
            if let members = NSFontManager.shared.availableMembers(ofFontFamily: fam) {
                for member in members {
                    if let psName = member.first as? String,
                       let font = NSFont(name: psName, size: size) {
                        badgeFontCache[size] = font
                        return font
                    }
                }
            }
        }
        let fallback = NSFont.monospacedSystemFont(ofSize: size, weight: .bold)
        badgeFontCache[size] = fallback
        return fallback
    }

    private func drawMoodOverlay(ctx: CGContext, centerX: CGFloat, topY: CGFloat) {
        switch mood {
        case .alert:
            let flashCyan = Int(phase * 4.5) % 2 == 0
            let bgColor = flashCyan
                ? CGColor(srgbRed: 0.00, green: 0.85, blue: 0.95, alpha: 0.95)
                : CGColor(srgbRed: 1.00, green: 0.72, blue: 0.00, alpha: 0.95)
            let borderColor = CGColor(srgbRed: 0.08, green: 0.06, blue: 0.15, alpha: 1.0)
            let text = labelText.isEmpty ? "!" : String(labelText.prefix(14))
            let font = PetCanvasView.resolveBadgeFont(size: 14.0)
            let textSize = (text as NSString).size(withAttributes: [.font: font])
            let bubbleWidth = max(34.0, ceil(textSize.width) + 18.0)
            let bubbleHeight = max(24.0, ceil(textSize.height) + 10.0)
            let bx = max(3.0, min(bounds.width - bubbleWidth - 3.0, centerX - bubbleWidth * 0.5))
            let bubbleRect = CGRect(x: bx, y: topY, width: bubbleWidth, height: bubbleHeight)

            ctx.setFillColor(borderColor)
            ctx.fill(bubbleRect.insetBy(dx: -2, dy: -2))
            ctx.setFillColor(bgColor)
            ctx.fill(bubbleRect)

            ctx.setFillColor(borderColor)
            ctx.fill(CGRect(x: centerX - 4, y: topY + bubbleHeight, width: 8, height: 5))
            ctx.setFillColor(bgColor)
            ctx.fill(CGRect(x: centerX - 3, y: topY + bubbleHeight - 1, width: 6, height: 4))

            drawBadgeText(text, in: bubbleRect, color: NSColor(srgbRed: 0.05, green: 0.04, blue: 0.12, alpha: 1.0), fontSize: 14.0)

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
            let font = PetCanvasView.resolveBadgeFont(size: 13.0)
            let textSize = (label as NSString).size(withAttributes: [.font: font])
            let w = max(36.0, ceil(textSize.width) + 14.0)
            drawBadgeText(
                label,
                in: CGRect(x: centerX - w * 0.5, y: topY - 1, width: w, height: 22),
                color: NSColor(srgbRed: 1.00, green: 0.85, blue: 0.15, alpha: 1.0),
                fontSize: 13.0
            )

        case .idle:
            if currentAnim == .napCurl || currentAnim == .loafMode {
                let drift = CGFloat((phase * 14.0).truncatingRemainder(dividingBy: 12.0))
                let zColor = NSColor(srgbRed: 0.66, green: 0.58, blue: 1.00, alpha: max(0.25, 1.0 - drift / 14.0))
                drawBadgeText(
                    "zZ",
                    in: CGRect(x: centerX + 10, y: topY + 12 - drift, width: 30, height: 18),
                    color: zColor,
                    fontSize: 12.0
                )
            }
        }
    }

    private func drawPixelStar(ctx: CGContext, x: CGFloat, y: CGFloat, color: CGColor) {
        ctx.setFillColor(color)
        ctx.fill(CGRect(x: x - 1, y: y - 4, width: 2, height: 8))
        ctx.fill(CGRect(x: x - 4, y: y - 1, width: 8, height: 2))
    }

    private func drawBadgeText(_ text: String, in rect: CGRect, color: NSColor, fontSize: CGFloat = 14.0) {
        let style = NSMutableParagraphStyle()
        style.alignment = .center
        let font = PetCanvasView.resolveBadgeFont(size: fontSize)
        let attrs: [NSAttributedString.Key: Any] = [
            .font: font,
            .foregroundColor: color,
            .paragraphStyle: style,
        ]
        let textSize = (text as NSString).size(withAttributes: attrs)
        let dy = max(0.0, (rect.height - textSize.height) * 0.5)
        let drawRect = CGRect(x: rect.origin.x, y: rect.origin.y + dy, width: rect.width, height: ceil(textSize.height) + 2.0)
        (text as NSString).draw(in: drawRect, withAttributes: attrs)
    }
}

final class PetOverlayController {
    private let spritePadX: Double = 96.0
    private let spritePadY: Double = 82.0
    private let trailTTL: Double = 0.65
    private let maxTrailPoints: Int = 45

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
    private var trail: [TrailPoint] = []
    private var animSwitchAt: Double = 0.0
    private var animStartedAt: Double = 0.0
    private var forcedTrickUntil: Double = 0.0
    private var cycleCounter: Int = 0
    private var timer: Timer?

    init() {
        let rect = NSRect(x: 0, y: 0, width: 192.0, height: 164.0)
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

        canvas = PetCanvasView(frame: NSRect(x: 0, y: 0, width: 192.0, height: 164.0))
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
            trail.removeAll(keepingCapacity: true)
            canvas.trail = []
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
                trail.removeAll(keepingCapacity: true)
            }
        }

        var moodChanged = false
        if let rawMood = cmd.mood, let parsedMood = PetMood(rawValue: rawMood) {
            if parsedMood != canvas.mood {
                canvas.mood = parsedMood
                moodChanged = true
            }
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

        if let rawTrick = cmd.trick, let parsedTrick = PetAnimation(rawValue: rawTrick) {
            canvas.currentAnim = parsedTrick
            animStartedAt = canvas.phase
            canvas.animElapsed = 0.0
            forcedTrickUntil = canvas.phase + 6.0
            animSwitchAt = forcedTrickUntil
        } else if moodChanged && canvas.phase >= forcedTrickUntil {
            pickNextAnimation(for: canvas.mood)
        }

        if isHidden && hasPosition {
            isHidden = false
            if canvas.phase >= forcedTrickUntil {
                pickNextAnimation(for: canvas.mood)
            }
            updateWindowBounds()
            window.orderFrontRegardless()
            canvas.needsDisplay = true
        }
    }

    private func pickNextAnimation(for mood: PetMood) {
        cycleCounter += 1
        let basePool: [PetAnimation]
        switch mood {
        case .idle:
            basePool = (cycleCounter % 4 == 0) ? (PetAnimation.idlePool + [.ufoAbductBeam, .backflipSpin, .matrixShades, .moonwalkGlide]) : PetAnimation.idlePool
        case .working:
            basePool = (cycleCounter % 4 == 0) ? (PetAnimation.workingPool + [.nyanSprint, .matrixShades, .backflipSpin]) : PetAnimation.workingPool
        case .alert:
            basePool = PetAnimation.alertPool
        case .celebrate:
            basePool = PetAnimation.specialPool
        }
        let filtered = basePool.filter { $0 != canvas.currentAnim }
        let chosen = filtered.randomElement() ?? basePool.first ?? .napCurl
        canvas.currentAnim = chosen
        animStartedAt = canvas.phase
        canvas.animElapsed = 0.0
        let duration = 6.5 + Double.random(in: 0.0...5.0)
        animSwitchAt = canvas.phase + duration
    }

    private func appendTrailSegment(fromX: Double, fromY: Double, toX: Double, toY: Double, bornAt: Double) {
        let segDist = hypot(toX - fromX, toY - fromY)
        let steps = max(1, min(12, Int(ceil(segDist / 6.0))))
        for i in 1...steps {
            let t = Double(i) / Double(steps)
            trail.append(
                TrailPoint(
                    x: fromX + (toX - fromX) * t,
                    y: fromY + (toY - fromY) * t,
                    bornAt: bornAt
                )
            )
        }
        if trail.count > maxTrailPoints {
            trail.removeFirst(trail.count - maxTrailPoints)
        }
    }

    private func step() {
        guard !isHidden, hasPosition else { return }

        tickCount += 1
        canvas.phase += 1.0 / 45.0
        let nowPhase = canvas.phase
        canvas.animElapsed = max(0.0, nowPhase - animStartedAt)
        trail.removeAll { (nowPhase - $0.bornAt) >= trailTTL }

        if nowPhase >= animSwitchAt && nowPhase >= forcedTrickUntil {
            pickNextAnimation(for: canvas.mood)
        }

        let dx = targetX - currentX
        let dy = targetY - currentY
        let dist = hypot(dx, dy)

        if dist > 1.0 {
            let speed = max(dist * 0.22, 4.5)
            let move = min(dist, speed)
            let prevX = currentX
            let prevY = currentY
            currentX += (dx / dist) * move
            currentY += (dy / dist) * move
            appendTrailSegment(fromX: prevX, fromY: prevY, toX: currentX, toY: currentY, bornAt: nowPhase)
            canvas.isMoving = dist > 3.5
            if abs(dx) > 3.0 {
                canvas.flipSprite = dx < 0.0
            }
            updateWindowBounds()
            canvas.needsDisplay = true
            return
        }

        if dist > 0.0 {
            currentX = targetX
            currentY = targetY
        }

        canvas.isMoving = false
        if let flip = explicitFlip {
            canvas.flipSprite = flip
        }

        if canvas.currentAnim == .nyanSprint && tickCount % 2 == 0 {
            let dir: Double = canvas.flipSprite ? 1.0 : -1.0
            let t = (nowPhase * 2.0).truncatingRemainder(dividingBy: 1.0)
            trail.append(TrailPoint(x: currentX + dir * (10.0 + t * 18.0), y: currentY + sin(nowPhase * 10.0) * 3.0, bornAt: nowPhase - 0.12))
            if trail.count > maxTrailPoints {
                trail.removeFirst(trail.count - maxTrailPoints)
            }
        }

        updateWindowBounds()
        canvas.needsDisplay = true
    }

    private func updateWindowBounds() {
        var minX = currentX - spritePadX
        var maxX = currentX + spritePadX
        var minY = currentY - spritePadY
        var maxY = currentY + spritePadY

        for pt in trail {
            minX = min(minX, pt.x - 16.0)
            maxX = max(maxX, pt.x + 16.0)
            minY = min(minY, pt.y - 24.0)
            maxY = max(maxY, pt.y + 24.0)
        }

        let width = max(192.0, ceil(maxX - minX))
        let height = max(164.0, ceil(maxY - minY))
        let primaryHeight = Double(NSScreen.screens.first?.frame.height ?? NSScreen.main?.frame.height ?? 1080.0)
        let nsOriginY = primaryHeight - (minY + height)

        canvas.petScreenX = currentX
        canvas.petScreenY = currentY
        canvas.windowOriginTopLeftX = minX
        canvas.windowOriginTopLeftY = minY
        canvas.trail = trail
        window.setFrame(NSRect(x: minX, y: nsOriginY, width: width, height: height), display: false)
        canvas.frame = NSRect(x: 0.0, y: 0.0, width: width, height: height)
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
