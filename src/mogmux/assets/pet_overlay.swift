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
    let anim: String?
    let chapter: String?
    let energy: Double?
    let tier: Int?
    let accent: String?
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
    // Idle (24)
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
    case readingManual = "reading_manual"
    case bonsaiTrim = "bonsai_trim"
    case campfireWarm = "campfire_warm"
    case rainUmbrella = "rain_umbrella"
    case stargazeBlanket = "stargaze_blanket"
    case fireflyJar = "firefly_jar"
    case telescopeSky = "telescope_sky"
    case vinylSpin = "vinyl_spin"
    case cassetteTape = "cassette_tape"
    case paperPlane = "paper_plane"
    case origamiCrane = "origami_crane"
    case fishingBobber = "fishing_bobber"

    // Working (18)
    case laptopHack = "laptop_hack"
    case keytarShred = "keytar_shred"
    case djTurntable = "dj_turntable"
    case wizardCast = "wizard_cast"
    case skateboardOllie = "skateboard_ollie"
    case jetpackHover = "jetpack_hover"
    case meditateLevitate = "meditate_levitate"
    case juggleTokens = "juggle_tokens"
    case solderPcb = "solder_pcb"
    case oscilloscopeTune = "oscilloscope_tune"
    case rubberDuck = "rubber_duck"
    case synthPatchbay = "synth_patchbay"
    case serverRackBlink = "server_rack_blink"
    case whiteboardMath = "whiteboard_math"
    case espressoDouble = "espresso_double"
    case floppySave = "floppy_save"
    case radarSweep = "radar_sweep"
    case terminalMatrix = "terminal_matrix"

    // Alert (11)
    case flagWave = "flag_wave"
    case megaphoneShout = "megaphone_shout"
    case sirenHat = "siren_hat"
    case jumpJacks = "jump_jacks"
    case laserEyes = "laser_eyes"
    case drumRoll = "drum_roll"
    case knockGlass = "knock_glass"
    case hourglassFlip = "hourglass_flip"
    case spotlightBeam = "spotlight_beam"
    case tapFoot = "tap_foot"
    case pagerBuzz = "pager_buzz"

    // Celebrate / Special / Wonder (11)
    case nyanSprint = "nyan_sprint"
    case backflipSpin = "backflip_spin"
    case moonwalkGlide = "moonwalk_glide"
    case ufoAbductBeam = "ufo_abduct_beam"
    case fireworksCheer = "fireworks_cheer"
    case matrixShades = "matrix_shades"
    case auroraCurtain = "aurora_curtain"
    case shootingStar = "shooting_star"
    case trophyLift = "trophy_lift"
    case confettiPop = "confetti_pop"
    case constellationDraw = "constellation_draw"

    static let idlePool: [PetAnimation] = [
        .napCurl, .groomPaw, .bigStretch, .yawnBig, .tailSwish, .earTwitchBlink,
        .loafMode, .sipCoffee, .ramenNom, .synthHeadphones, .chaseLaser, .butterflyWatch,
        .readingManual, .bonsaiTrim, .campfireWarm, .rainUmbrella, .stargazeBlanket,
        .fireflyJar, .telescopeSky, .vinylSpin, .cassetteTape, .paperPlane,
        .origamiCrane, .fishingBobber,
    ]
    static let workingPool: [PetAnimation] = [
        .laptopHack, .keytarShred, .djTurntable, .wizardCast, .skateboardOllie,
        .jetpackHover, .meditateLevitate, .juggleTokens, .solderPcb, .oscilloscopeTune,
        .rubberDuck, .synthPatchbay, .serverRackBlink, .whiteboardMath, .espressoDouble,
        .floppySave, .radarSweep, .terminalMatrix,
    ]
    static let alertPool: [PetAnimation] = [
        .flagWave, .megaphoneShout, .sirenHat, .jumpJacks, .laserEyes, .drumRoll,
        .knockGlass, .hourglassFlip, .spotlightBeam, .tapFoot, .pagerBuzz,
    ]
    static let specialPool: [PetAnimation] = [
        .nyanSprint, .backflipSpin, .moonwalkGlide, .ufoAbductBeam, .fireworksCheer,
        .matrixShades, .auroraCurtain, .shootingStar, .trophyLift, .confettiPop,
        .constellationDraw,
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

private let lookUpFrame: [String] = [
    "................",
    "..kk........kk..",
    ".kvmk......kmvk.",
    ".kvlvkkkkkkvlvk.",
    ".kvkcwwccwwckvk.",
    ".kvkcccccccckvk.",
    ".kvvvkkmmkkvvvk.",
    "..kkvvvvvvvvkk..",
    "...kcccccccck...",
    "...kvwwwwwwvk...",
    "..kkvvwwwwvvkk..",
    "kmkvvvvvvvvvvk..",
    ".kkkvvwwwwvvvk..",
    "...kkwwkkwwkk...",
    "....kkk..kkkk...",
    "................",
]

private let typingFrame0: [String] = [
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
    "kmkkvvvvvvvvvwwk",
    ".kk.kvvwwwwvk.kk",
    "....kkk..kkkk...",
    "................",
]

private let typingFrame1: [String] = [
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
    "..kkvvwwwwvvwwk.",
    "kmkkvvvvvvvvvk..",
    ".kk.kvvwwwwvk...",
    "....kkk..kkkk...",
    "................",
]

private let tapFootFrame: [String] = [
    "................",
    "..kk........kk..",
    ".kvmk......kmvk.",
    ".kvlvkkkkkkvlvk.",
    ".kvvvvvvvvvvvvk.",
    ".kvkccckkccckvk.",
    ".kvkwwckkwwckvk.",
    ".kvvvkkmmkkvvvk.",
    "..kkcccccccckk..",
    "...kvwwwwwwvk...",
    "..kkvvwwwwvvkk..",
    "kmkvvvvvvvvvvk..",
    ".kk.kwwkkwwkk...",
    "....kkk..kkkk...",
    "........kwwk....",
    "........kkkk....",
]

private let sleepDeepFrame: [String] = [
    "................",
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
    ".kkkkkkkkkkkkkk.",
    "kvvvwwwwwwwwvvvk",
    ".kkkkkkkkkkkkkk.",
]

final class OverlayWindow: NSWindow {
    override var canBecomeKey: Bool { false }
    override var canBecomeMain: Bool { false }
}

final class PetCanvasView: NSView {
    var mood: PetMood = .idle
    var currentAnim: PetAnimation = .napCurl
    var chapter: String = "cozy"
    var energy: Double = 0.75
    var tier: Int = 0
    var accent: String = "day"
    var labelText: String = ""
    var flipSprite: Bool = false
    var isMoving: Bool = false
    var isBlinking: Bool = false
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
        case .confettiPop, .trophyLift:
            dyOffset = CGFloat(-5.0 * abs(sin(phase * 7.5)))
        case .napCurl, .loafMode, .stargazeBlanket:
            dyOffset = (sin(phase * 1.6) > 0.6) ? 1.0 : 0.0
        default:
            if isMoving {
                dyOffset = (Int(phase * 10.0) % 2 == 0) ? -1.5 : 0.0
            } else if mood == .working {
                dyOffset = CGFloat(round(sin(phase * (6.0 + 4.0 * energy)) * 1.2))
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
        drawTierEvolution(ctx: ctx, cx: drawCenterX, cy: drawCenterY, spriteX: spriteX, spriteY: spriteY, px: px)
        ctx.restoreGState()

        // Foreground props, particles, beams & mood badges
        drawFrontProps(ctx: ctx, cx: drawCenterX, cy: drawCenterY, spriteX: spriteX, spriteY: spriteY, px: px)
        drawMoodOverlay(ctx: ctx, centerX: drawCenterX, topY: max(4.0, spriteY - 34.0))
    }

    private func drawTierEvolution(ctx: CGContext, cx: CGFloat, cy: CGFloat, spriteX: CGFloat, spriteY: CGFloat, px: CGFloat) {
        if tier >= 1 && !isMoving && currentAnim != .loafMode {
            // Subtle gold/cyan companion collar clasp at neck row 9
            let collarY = spriteY + 9.0 * px
            let claspColor = tier >= 3
                ? CGColor(srgbRed: 0.00, green: 0.96, blue: 1.00, alpha: 0.95)
                : CGColor(srgbRed: 1.00, green: 0.80, blue: 0.15, alpha: 0.95)
            ctx.setFillColor(claspColor)
            ctx.fill(CGRect(x: cx - px, y: collarY, width: px * 2, height: px * 0.8))
        }
        if tier >= 5 && (mood == .celebrate || currentAnim == .trophyLift) {
            // Tiny pixel crown glint on top tier achievements
            ctx.setFillColor(CGColor(srgbRed: 1.00, green: 0.82, blue: 0.10, alpha: 1.0))
            ctx.fill(CGRect(x: cx - 6, y: spriteY - 3, width: 12, height: 3))
            ctx.fill(CGRect(x: cx - 6, y: spriteY - 6, width: 3, height: 3))
            ctx.fill(CGRect(x: cx - 1.5, y: spriteY - 7, width: 3, height: 4))
            ctx.fill(CGRect(x: cx + 3, y: spriteY - 6, width: 3, height: 3))
        }
    }

    private func selectSpriteFrame() -> [String] {
        if isMoving {
            return (Int(phase * 9.0) % 2 == 0) ? walkFrame0 : walkFrame1
        }
        switch currentAnim {
        case .napCurl:
            return (sin(phase * 1.2) > 0.0) ? idleFrame : sleepDeepFrame
        case .loafMode:
            return loafFrame
        case .groomPaw:
            return (Int(phase * 4.0) % 2 == 0) ? groomFrame0 : groomFrame1
        case .bigStretch:
            return stretchFrame
        case .yawnBig:
            return ((Int(phase * 2.0) % 2) == 0) ? yawnFrame : sitBlinkFrame
        case .tailSwish, .earTwitchBlink:
            return isBlinking ? sitBlinkFrame : sitFrame
        case .stargazeBlanket, .telescopeSky, .auroraCurtain, .shootingStar, .constellationDraw, .butterflyWatch, .paperPlane, .fireflyJar:
            return isBlinking ? sitBlinkFrame : lookUpFrame
        case .laptopHack, .solderPcb, .oscilloscopeTune, .synthPatchbay, .terminalMatrix, .floppySave:
            return (Int(phase * 7.0) % 2 == 0) ? typingFrame0 : typingFrame1
        case .tapFoot, .hourglassFlip, .knockGlass:
            return (Int(phase * 4.0) % 2 == 0) ? tapFootFrame : (isBlinking ? sitBlinkFrame : sitFrame)
        case .sipCoffee, .ramenNom, .synthHeadphones, .readingManual, .bonsaiTrim, .campfireWarm, .rainUmbrella,
             .vinylSpin, .cassetteTape, .origamiCrane, .fishingBobber, .keytarShred, .djTurntable, .wizardCast,
             .meditateLevitate, .juggleTokens, .rubberDuck, .serverRackBlink, .whiteboardMath, .espressoDouble,
             .radarSweep, .drumRoll, .sirenHat, .spotlightBeam, .pagerBuzz, .matrixShades:
            return isBlinking ? sitBlinkFrame : sitFrame
        case .chaseLaser, .nyanSprint, .moonwalkGlide:
            return (Int(phase * 9.0) % 2 == 0) ? walkFrame0 : walkFrame1
        case .skateboardOllie, .jetpackHover, .ufoAbductBeam, .backflipSpin, .fireworksCheer, .flagWave,
             .megaphoneShout, .trophyLift, .confettiPop:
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

        case .auroraCurtain:
            // Shimmering polar synth aurora bands arching overhead
            for band in 0..<6 {
                let x = cx - 26.0 + CGFloat(band) * 9.0
                let h = CGFloat(14.0 + sin(phase * 2.4 + Double(band) * 0.8) * 6.0)
                let y = max(4.0, spriteY - 26.0 + CGFloat(cos(phase * 2.0 + Double(band)) * 3.0))
                let c = (band % 2 == 0)
                    ? CGColor(srgbRed: 0.15, green: 0.96, blue: 0.72, alpha: 0.48)
                    : CGColor(srgbRed: 0.52, green: 0.36, blue: 1.00, alpha: 0.45)
                ctx.setFillColor(c)
                ctx.fill(CGRect(x: x, y: y, width: 7, height: h))
            }

        case .shootingStar:
            // Golden meteor + fading pixel tail streaking overhead
            let p = (animElapsed * 0.9).truncatingRemainder(dividingBy: 1.0)
            let sx = cx - 32.0 + CGFloat(p) * 64.0
            let sy = max(6.0, spriteY - 24.0 + CGFloat(p) * 14.0)
            for tail in 0..<5 {
                let alpha = CGFloat(0.90 - Double(tail) * 0.18)
                ctx.setFillColor(CGColor(srgbRed: 1.0, green: 0.88, blue: 0.35, alpha: alpha))
                ctx.fill(CGRect(x: sx - CGFloat(tail * 4), y: sy - CGFloat(tail) * 1.2, width: 3, height: 2))
            }
            ctx.setFillColor(CGColor(srgbRed: 1.0, green: 1.0, blue: 1.0, alpha: 1.0))
            ctx.fill(CGRect(x: sx, y: sy - 1, width: 4, height: 4))

        case .constellationDraw:
            // Twinkling 5-star synth constellation overhead
            let pts: [(CGFloat, CGFloat)] = [(-20, -18), (-8, -24), (4, -17), (16, -25), (24, -14)]
            let revealed = 1 + (Int(phase * 2.5) % pts.count)
            ctx.setFillColor(CGColor(srgbRed: 0.0, green: 0.96, blue: 1.0, alpha: 0.45))
            for i in 0..<max(0, revealed - 1) {
                let p0 = pts[i]
                let p1 = pts[i + 1]
                for step in 0...4 {
                    let t = CGFloat(step) / 4.0
                    let px = cx + p0.0 + (p1.0 - p0.0) * t
                    let py = max(5.0, spriteY + p0.1 + (p1.1 - p0.1) * t)
                    ctx.fill(CGRect(x: px, y: py, width: 2, height: 2))
                }
            }
            ctx.setFillColor(CGColor(srgbRed: 1.0, green: 0.92, blue: 0.45, alpha: 1.0))
            for i in 0..<revealed {
                let pt = pts[i]
                ctx.fill(CGRect(x: cx + pt.0 - 1, y: max(4.0, spriteY + pt.1 - 1), width: 4, height: 4))
            }

        default:
            break
        }
    }

    private func drawFrontProps(ctx: CGContext, cx: CGFloat, cy: CGFloat, spriteX: CGFloat, spriteY: CGFloat, px: CGFloat) {
        let dir: CGFloat = flipSprite ? -1.0 : 1.0
        if !drawIdleProps(ctx: ctx, cx: cx, cy: cy, spriteX: spriteX, spriteY: spriteY, dir: dir) {
            if !drawWorkProps(ctx: ctx, cx: cx, cy: cy, spriteX: spriteX, spriteY: spriteY, dir: dir) {
                drawAlertCelebrateProps(ctx: ctx, cx: cx, cy: cy, spriteX: spriteX, spriteY: spriteY, px: px, dir: dir)
            }
        }
    }

    private func drawIdleProps(ctx: CGContext, cx: CGFloat, cy: CGFloat, spriteX: CGFloat, spriteY: CGFloat, dir: CGFloat) -> Bool {
        switch currentAnim {
        case .sipCoffee:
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
            return true

        case .ramenNom:
            let rx = cx + dir * 16.0
            let ry = cy + 8.0
            ctx.setFillColor(CGColor(srgbRed: 1.0, green: 0.24, blue: 0.62, alpha: 1.0))
            ctx.fill(CGRect(x: rx - 8, y: ry + 4, width: 16, height: 8))
            ctx.setFillColor(CGColor(srgbRed: 1.0, green: 0.85, blue: 0.35, alpha: 1.0))
            ctx.fill(CGRect(x: rx - 6, y: ry + 1, width: 12, height: 4))
            let chopY = CGFloat(sin(phase * 10.0) * 2.5)
            ctx.setFillColor(CGColor(srgbRed: 0.0, green: 0.96, blue: 1.0, alpha: 1.0))
            ctx.fill(CGRect(x: rx - 4, y: ry - 4 + chopY, width: 12, height: 2))
            return true

        case .synthHeadphones:
            ctx.setFillColor(CGColor(srgbRed: 0.0, green: 0.96, blue: 1.0, alpha: 1.0))
            ctx.fill(CGRect(x: spriteX + 8, y: spriteY + 1, width: 32, height: 3))
            ctx.fill(CGRect(x: spriteX + 2, y: spriteY + 10, width: 5, height: 11))
            ctx.fill(CGRect(x: spriteX + 41, y: spriteY + 10, width: 5, height: 11))
            ctx.setFillColor(CGColor(srgbRed: 1.0, green: 0.24, blue: 0.62, alpha: 1.0))
            ctx.fill(CGRect(x: spriteX + 3, y: spriteY + 12, width: 3, height: 7))
            ctx.fill(CGRect(x: spriteX + 42, y: spriteY + 12, width: 3, height: 7))
            return true

        case .chaseLaser:
            let lx = cx + dir * (26.0 + CGFloat(sin(phase * 12.0) * 6.0))
            let ly = cy + 16.0
            ctx.setFillColor(CGColor(srgbRed: 1.0, green: 0.15, blue: 0.25, alpha: 0.45))
            ctx.fill(CGRect(x: lx - 4, y: ly - 4, width: 8, height: 8))
            ctx.setFillColor(CGColor(srgbRed: 1.0, green: 0.35, blue: 0.45, alpha: 1.0))
            ctx.fill(CGRect(x: lx - 2, y: ly - 2, width: 4, height: 4))
            return true

        case .butterflyWatch:
            let bx = cx + CGFloat(sin(phase * 3.5) * 18.0)
            let by = spriteY - 8.0 + CGFloat(cos(phase * 7.0) * 5.0)
            let wingW: CGFloat = (Int(phase * 12.0) % 2 == 0) ? 4.0 : 2.0
            ctx.setFillColor(CGColor(srgbRed: 1.0, green: 0.85, blue: 0.25, alpha: 0.95))
            ctx.fill(CGRect(x: bx - wingW - 1, y: by, width: wingW, height: 4))
            ctx.fill(CGRect(x: bx + 1, y: by, width: wingW, height: 4))
            ctx.setFillColor(CGColor(srgbRed: 1.0, green: 1.0, blue: 1.0, alpha: 1.0))
            ctx.fill(CGRect(x: bx - 1, y: by, width: 2, height: 5))
            return true

        case .readingManual:
            let rx = cx + dir * 15.0
            let ry = cy + 7.0
            ctx.setFillColor(CGColor(srgbRed: 0.95, green: 0.93, blue: 0.86, alpha: 1.0))
            ctx.fill(CGRect(x: rx - 9, y: ry, width: 18, height: 11))
            ctx.setFillColor(CGColor(srgbRed: 0.0, green: 0.85, blue: 0.95, alpha: 1.0))
            ctx.fill(CGRect(x: rx - 1, y: ry, width: 2, height: 11))
            ctx.fill(CGRect(x: rx - 7, y: ry + 3, width: 5, height: 2))
            ctx.fill(CGRect(x: rx + 2, y: ry + 5, width: 5, height: 2))
            return true

        case .bonsaiTrim:
            let tx = cx + dir * 20.0
            let ty = cy + 6.0
            ctx.setFillColor(CGColor(srgbRed: 0.55, green: 0.35, blue: 0.24, alpha: 1.0))
            ctx.fill(CGRect(x: tx - 6, y: ty + 10, width: 12, height: 6))
            ctx.fill(CGRect(x: tx - 2, y: ty + 3, width: 4, height: 7))
            ctx.setFillColor(CGColor(srgbRed: 0.20, green: 0.92, blue: 0.55, alpha: 1.0))
            ctx.fill(CGRect(x: tx - 9, y: ty - 4, width: 18, height: 8))
            let dropY = CGFloat((phase * 12.0).truncatingRemainder(dividingBy: 14.0))
            ctx.setFillColor(CGColor(srgbRed: 1.0, green: 0.45, blue: 0.72, alpha: 0.95))
            ctx.fill(CGRect(x: tx + 3, y: ty + dropY, width: 3, height: 3))
            return true

        case .campfireWarm:
            let fx = cx + dir * 21.0
            let fy = cy + 14.0
            ctx.setFillColor(CGColor(srgbRed: 0.45, green: 0.26, blue: 0.16, alpha: 1.0))
            ctx.fill(CGRect(x: fx - 7, y: fy + 5, width: 14, height: 4))
            let flick = CGFloat(abs(sin(phase * 12.0)) * 5.0)
            ctx.setFillColor(CGColor(srgbRed: 1.0, green: 0.42, blue: 0.05, alpha: 0.95))
            ctx.fill(CGRect(x: fx - 5, y: fy - 4 - flick, width: 10, height: 9 + flick))
            ctx.setFillColor(CGColor(srgbRed: 1.0, green: 0.88, blue: 0.30, alpha: 1.0))
            ctx.fill(CGRect(x: fx - 2, y: fy - 1 - flick * 0.5, width: 4, height: 6))
            return true

        case .rainUmbrella:
            ctx.setFillColor(CGColor(srgbRed: 1.0, green: 0.24, blue: 0.62, alpha: 1.0))
            ctx.fill(CGRect(x: cx - 18, y: spriteY - 9, width: 36, height: 6))
            ctx.fill(CGRect(x: cx - 12, y: spriteY - 13, width: 24, height: 4))
            ctx.setFillColor(CGColor(srgbRed: 0.90, green: 0.94, blue: 1.0, alpha: 1.0))
            ctx.fill(CGRect(x: cx - 1, y: spriteY - 3, width: 2, height: 12))
            ctx.setFillColor(CGColor(srgbRed: 0.0, green: 0.92, blue: 1.0, alpha: 0.80))
            for d in 0..<4 {
                let ry = CGFloat((phase * 34.0 + Double(d * 7)).truncatingRemainder(dividingBy: 28.0))
                ctx.fill(CGRect(x: cx - 16 + CGFloat(d * 10), y: spriteY - 4 + ry, width: 2, height: 5))
            }
            return true

        case .stargazeBlanket:
            ctx.setFillColor(CGColor(srgbRed: 0.36, green: 0.24, blue: 0.85, alpha: 0.92))
            ctx.fill(CGRect(x: cx - 22, y: cy + 8, width: 44, height: 12))
            ctx.setFillColor(CGColor(srgbRed: 1.0, green: 0.85, blue: 0.25, alpha: 0.95))
            ctx.fill(CGRect(x: cx - 14, y: cy + 12, width: 4, height: 4))
            ctx.fill(CGRect(x: cx + 10, y: cy + 11, width: 4, height: 4))
            return true

        case .fireflyJar:
            let jx = cx + dir * 20.0
            let jy = cy + 6.0
            ctx.setFillColor(CGColor(srgbRed: 0.65, green: 0.92, blue: 1.0, alpha: 0.35))
            ctx.fill(CGRect(x: jx - 6, y: jy, width: 12, height: 14))
            ctx.setFillColor(CGColor(srgbRed: 0.85, green: 0.95, blue: 1.0, alpha: 0.90))
            ctx.fill(CGRect(x: jx - 5, y: jy - 2, width: 10, height: 3))
            for f in 0..<3 {
                let fx = jx + CGFloat(sin(phase * 4.0 + Double(f) * 2.1) * 4.0)
                let fy = jy + 6.0 + CGFloat(cos(phase * 5.0 + Double(f) * 1.7) * 4.0)
                ctx.setFillColor(CGColor(srgbRed: 0.82, green: 1.0, blue: 0.30, alpha: 1.0))
                ctx.fill(CGRect(x: fx - 1.5, y: fy - 1.5, width: 3, height: 3))
            }
            return true

        case .telescopeSky:
            let tx = cx + dir * 16.0
            let ty = spriteY + 10.0
            ctx.setFillColor(CGColor(srgbRed: 0.82, green: 0.86, blue: 0.96, alpha: 1.0))
            ctx.fill(CGRect(x: tx - 6, y: ty, width: 16, height: 5))
            ctx.setFillColor(CGColor(srgbRed: 0.0, green: 0.96, blue: 1.0, alpha: 1.0))
            ctx.fill(CGRect(x: tx + 10, y: ty - 2, width: 4, height: 7))
            ctx.setFillColor(CGColor(srgbRed: 0.45, green: 0.48, blue: 0.60, alpha: 1.0))
            ctx.fill(CGRect(x: tx, y: ty + 5, width: 3, height: 14))
            return true

        case .vinylSpin:
            let vx = cx + dir * 20.0
            let vy = cy + 6.0
            ctx.setFillColor(CGColor(srgbRed: 0.09, green: 0.09, blue: 0.14, alpha: 1.0))
            ctx.fill(CGRect(x: vx - 9, y: vy, width: 18, height: 14))
            ctx.setFillColor(CGColor(srgbRed: 1.0, green: 0.24, blue: 0.62, alpha: 1.0))
            ctx.fill(CGRect(x: vx - 3, y: vy + 4, width: 6, height: 6))
            let glint = Int(phase * 8.0) % 2 == 0
            ctx.setFillColor(CGColor(srgbRed: 0.0, green: 0.96, blue: 1.0, alpha: 0.9))
            ctx.fill(CGRect(x: vx + (glint ? -6 : 4), y: vy + 2, width: 3, height: 2))
            return true

        case .cassetteTape:
            let tx = cx + dir * 20.0
            let ty = cy + 7.0
            ctx.setFillColor(CGColor(srgbRed: 0.95, green: 0.45, blue: 0.15, alpha: 1.0))
            ctx.fill(CGRect(x: tx - 10, y: ty, width: 20, height: 12))
            ctx.setFillColor(CGColor(srgbRed: 0.10, green: 0.10, blue: 0.18, alpha: 1.0))
            ctx.fill(CGRect(x: tx - 7, y: ty + 3, width: 14, height: 5))
            let s = (Int(phase * 10.0) % 2 == 0) ? CGFloat(0.0) : CGFloat(1.0)
            ctx.setFillColor(CGColor(srgbRed: 0.95, green: 0.95, blue: 1.0, alpha: 1.0))
            ctx.fill(CGRect(x: tx - 5 + s, y: ty + 4, width: 3, height: 3))
            ctx.fill(CGRect(x: tx + 2 - s, y: ty + 4, width: 3, height: 3))
            return true

        case .paperPlane:
            let pxPos = cx + CGFloat(sin(phase * 2.8) * 20.0)
            let pyPos = spriteY - 8.0 + CGFloat(cos(phase * 4.2) * 5.0)
            ctx.setFillColor(CGColor(srgbRed: 0.96, green: 0.98, blue: 1.0, alpha: 1.0))
            ctx.fill(CGRect(x: pxPos - 6, y: pyPos, width: 12, height: 3))
            ctx.fill(CGRect(x: pxPos - 2, y: pyPos - 3, width: 6, height: 3))
            ctx.setFillColor(CGColor(srgbRed: 0.0, green: 0.96, blue: 1.0, alpha: 0.7))
            ctx.fill(CGRect(x: pxPos - 10, y: pyPos + 1, width: 3, height: 2))
            return true

        case .origamiCrane:
            let ox = cx + dir * 18.0
            let oy = cy + 9.0
            ctx.setFillColor(CGColor(srgbRed: 0.0, green: 0.96, blue: 1.0, alpha: 1.0))
            ctx.fill(CGRect(x: ox - 5, y: oy + 2, width: 10, height: 5))
            ctx.fill(CGRect(x: ox + 3, y: oy - 3, width: 3, height: 6))
            let wingUp = Int(phase * 3.0) % 2 == 0
            ctx.fill(CGRect(x: ox - 8, y: wingUp ? oy - 2 : oy + 1, width: 6, height: 3))
            return true

        case .fishingBobber:
            let fx = cx + dir * 20.0
            ctx.setFillColor(CGColor(srgbRed: 0.75, green: 0.55, blue: 0.35, alpha: 1.0))
            ctx.fill(CGRect(x: fx - 6, y: cy - 6, width: 14, height: 2))
            let bob = CGFloat(sin(phase * 4.0) * 3.0)
            ctx.setFillColor(CGColor(srgbRed: 0.85, green: 0.92, blue: 1.0, alpha: 0.85))
            ctx.fill(CGRect(x: fx + 7, y: cy - 4, width: 1.5, height: 18 + bob))
            ctx.setFillColor(CGColor(srgbRed: 1.0, green: 0.24, blue: 0.35, alpha: 1.0))
            ctx.fill(CGRect(x: fx + 5, y: cy + 14 + bob, width: 5, height: 5))
            return true

        default:
            return false
        }
    }

    private func drawWorkProps(ctx: CGContext, cx: CGFloat, cy: CGFloat, spriteX: CGFloat, spriteY: CGFloat, dir: CGFloat) -> Bool {
        switch currentAnim {
        case .laptopHack:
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
            return true

        case .keytarShred:
            let gx = cx - 14.0
            let gy = cy + 6.0
            ctx.setFillColor(CGColor(srgbRed: 1.0, green: 0.24, blue: 0.62, alpha: 1.0))
            ctx.fill(CGRect(x: gx, y: gy, width: 22, height: 7))
            ctx.setFillColor(CGColor(srgbRed: 0.95, green: 0.95, blue: 1.0, alpha: 1.0))
            ctx.fill(CGRect(x: gx + 3, y: gy + 2, width: 12, height: 3))
            ctx.setFillColor(CGColor(srgbRed: 0.0, green: 0.96, blue: 1.0, alpha: 1.0))
            ctx.fill(CGRect(x: gx + 20, y: gy + 1, width: 9, height: 3))
            return true

        case .djTurntable:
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
            return true

        case .wizardCast:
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
            return true

        case .skateboardOllie:
            let sx = cx - 16.0
            let sy = spriteY + 46.0
            ctx.setFillColor(CGColor(srgbRed: 1.0, green: 0.24, blue: 0.62, alpha: 1.0))
            ctx.fill(CGRect(x: sx, y: sy, width: 32, height: 4))
            ctx.setFillColor(CGColor(srgbRed: 0.0, green: 0.96, blue: 1.0, alpha: 1.0))
            ctx.fill(CGRect(x: sx + 4, y: sy + 4, width: 5, height: 4))
            ctx.fill(CGRect(x: sx + 23, y: sy + 4, width: 5, height: 4))
            return true

        case .juggleTokens:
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
            return true

        case .solderPcb:
            let px = cx + dir * 18.0
            let py = cy + 10.0
            ctx.setFillColor(CGColor(srgbRed: 0.12, green: 0.68, blue: 0.36, alpha: 1.0))
            ctx.fill(CGRect(x: px - 9, y: py + 4, width: 18, height: 7))
            ctx.setFillColor(CGColor(srgbRed: 0.80, green: 0.85, blue: 0.95, alpha: 1.0))
            ctx.fill(CGRect(x: px - 2, y: py - 5, width: 4, height: 8))
            if Int(phase * 12.0) % 3 == 0 {
                ctx.setFillColor(CGColor(srgbRed: 1.0, green: 0.90, blue: 0.25, alpha: 1.0))
                ctx.fill(CGRect(x: px - 4, y: py + 1, width: 4, height: 4))
                ctx.fill(CGRect(x: px + 2, y: py - 1, width: 3, height: 3))
            }
            return true

        case .oscilloscopeTune:
            let ox = cx + dir * 20.0
            let oy = cy + 4.0
            ctx.setFillColor(CGColor(srgbRed: 0.16, green: 0.18, blue: 0.28, alpha: 1.0))
            ctx.fill(CGRect(x: ox - 11, y: oy, width: 22, height: 15))
            ctx.setFillColor(CGColor(srgbRed: 0.04, green: 0.14, blue: 0.10, alpha: 1.0))
            ctx.fill(CGRect(x: ox - 9, y: oy + 2, width: 18, height: 11))
            ctx.setFillColor(CGColor(srgbRed: 0.20, green: 1.0, blue: 0.55, alpha: 1.0))
            for k in 0..<8 {
                let wy = CGFloat(sin(phase * 9.0 + Double(k) * 0.9) * 3.5)
                ctx.fill(CGRect(x: ox - 8 + CGFloat(k * 2), y: oy + 6.5 + wy, width: 2, height: 2))
            }
            return true

        case .rubberDuck:
            let dx = cx + dir * 20.0
            let dy = cy + 10.0
            ctx.setFillColor(CGColor(srgbRed: 1.0, green: 0.84, blue: 0.10, alpha: 1.0))
            ctx.fill(CGRect(x: dx - 6, y: dy + 4, width: 12, height: 7))
            ctx.fill(CGRect(x: dx - 3, y: dy - 2, width: 7, height: 7))
            ctx.setFillColor(CGColor(srgbRed: 1.0, green: 0.48, blue: 0.05, alpha: 1.0))
            ctx.fill(CGRect(x: dx + 4, y: dy + 1, width: 4, height: 3))
            ctx.setFillColor(CGColor(srgbRed: 0.05, green: 0.05, blue: 0.10, alpha: 1.0))
            ctx.fill(CGRect(x: dx + 1, y: dy, width: 2, height: 2))
            return true

        case .synthPatchbay:
            let sx = cx - 15.0
            let sy = cy + 7.0
            ctx.setFillColor(CGColor(srgbRed: 0.18, green: 0.16, blue: 0.30, alpha: 1.0))
            ctx.fill(CGRect(x: sx, y: sy, width: 30, height: 13))
            let b0 = Int(phase * 10.0) % 4
            for col in 0..<4 {
                ctx.setFillColor(col == b0 ? CGColor(srgbRed: 1.0, green: 0.24, blue: 0.62, alpha: 1.0) : CGColor(srgbRed: 0.0, green: 0.96, blue: 1.0, alpha: 0.85))
                ctx.fill(CGRect(x: sx + 3 + CGFloat(col * 7), y: sy + 3, width: 4, height: 4))
                ctx.fill(CGRect(x: sx + 4 + CGFloat(col * 7), y: sy + 9, width: 2, height: 3))
            }
            return true

        case .serverRackBlink:
            let rx = cx + dir * 21.0
            let ry = cy - 4.0
            ctx.setFillColor(CGColor(srgbRed: 0.12, green: 0.14, blue: 0.22, alpha: 1.0))
            ctx.fill(CGRect(x: rx - 7, y: ry, width: 14, height: 24))
            for r in 0..<4 {
                let on = (Int(phase * 9.0) + r) % 2 == 0
                ctx.setFillColor(on ? CGColor(srgbRed: 0.20, green: 1.0, blue: 0.55, alpha: 1.0) : CGColor(srgbRed: 0.0, green: 0.85, blue: 0.95, alpha: 0.45))
                ctx.fill(CGRect(x: rx - 4, y: ry + 3 + CGFloat(r * 5), width: 8, height: 2))
            }
            return true

        case .whiteboardMath:
            let wx = cx + dir * 20.0
            let wy = cy - 2.0
            ctx.setFillColor(CGColor(srgbRed: 0.94, green: 0.96, blue: 1.0, alpha: 1.0))
            ctx.fill(CGRect(x: wx - 11, y: wy, width: 22, height: 16))
            ctx.setFillColor(CGColor(srgbRed: 0.0, green: 0.65, blue: 0.95, alpha: 1.0))
            ctx.fill(CGRect(x: wx - 8, y: wy + 3, width: 9, height: 2))
            ctx.fill(CGRect(x: wx - 8, y: wy + 7, width: 14, height: 2))
            ctx.setFillColor(CGColor(srgbRed: 1.0, green: 0.24, blue: 0.62, alpha: 1.0))
            ctx.fill(CGRect(x: wx - 8, y: wy + 11, width: 11, height: 2))
            return true

        case .espressoDouble:
            let ex = cx + dir * 18.0
            let ey = cy + 9.0
            ctx.setFillColor(CGColor(srgbRed: 1.0, green: 0.72, blue: 0.10, alpha: 1.0))
            ctx.fill(CGRect(x: ex - 4, y: ey, width: 8, height: 9))
            ctx.fill(CGRect(x: ex + 6, y: ey, width: 8, height: 9))
            ctx.setFillColor(CGColor(srgbRed: 0.0, green: 0.96, blue: 1.0, alpha: 0.95))
            let zap = CGFloat((phase * 14.0).truncatingRemainder(dividingBy: 6.0))
            ctx.fill(CGRect(x: ex - 1, y: ey - 5 - zap, width: 2, height: 4))
            ctx.fill(CGRect(x: ex + 9, y: ey - 7 - zap, width: 2, height: 4))
            return true

        case .floppySave:
            let fx = cx + dir * 18.0
            let fy = cy + 5.0 + CGFloat(sin(phase * 4.0) * 3.0)
            ctx.setFillColor(CGColor(srgbRed: 0.30, green: 0.45, blue: 1.0, alpha: 1.0))
            ctx.fill(CGRect(x: fx - 7, y: fy, width: 14, height: 14))
            ctx.setFillColor(CGColor(srgbRed: 0.88, green: 0.92, blue: 1.0, alpha: 1.0))
            ctx.fill(CGRect(x: fx - 4, y: fy + 1, width: 8, height: 5))
            ctx.fill(CGRect(x: fx - 5, y: fy + 8, width: 10, height: 5))
            return true

        case .radarSweep:
            let rx = cx + dir * 20.0
            let ry = cy + 5.0
            ctx.setFillColor(CGColor(srgbRed: 0.04, green: 0.22, blue: 0.16, alpha: 0.95))
            ctx.fill(CGRect(x: rx - 9, y: ry, width: 18, height: 18))
            ctx.setFillColor(CGColor(srgbRed: 0.20, green: 1.0, blue: 0.55, alpha: 1.0))
            let a = phase * 5.0
            ctx.fill(CGRect(x: rx - 1, y: ry + 8, width: 3, height: 3))
            ctx.fill(CGRect(x: rx + CGFloat(cos(a) * 6.0), y: ry + 8 + CGFloat(sin(a) * 6.0), width: 3, height: 3))
            return true

        case .terminalMatrix:
            ctx.setFillColor(CGColor(srgbRed: 0.20, green: 1.0, blue: 0.55, alpha: 0.92))
            for col in 0..<4 {
                let x = cx - 22.0 + CGFloat(col * 14)
                let yOff = CGFloat((phase * 24.0 + Double(col * 6)).truncatingRemainder(dividingBy: 26.0))
                ctx.fill(CGRect(x: x, y: spriteY - 8 + yOff, width: 2, height: 6))
            }
            return true

        default:
            return false
        }
    }

    private func drawAlertCelebrateProps(ctx: CGContext, cx: CGFloat, cy: CGFloat, spriteX: CGFloat, spriteY: CGFloat, px: CGFloat, dir: CGFloat) {
        switch currentAnim {
        case .flagWave:
            let fx = cx + dir * 20.0
            let fy = spriteY + 4.0
            ctx.setFillColor(CGColor(srgbRed: 0.92, green: 0.94, blue: 1.0, alpha: 1.0))
            ctx.fill(CGRect(x: fx, y: fy - 10, width: 2, height: 26))
            let wave = (Int(phase * 10.0) % 2 == 0) ? CGFloat(0.0) : CGFloat(2.0)
            ctx.setFillColor(CGColor(srgbRed: 1.0, green: 0.72, blue: 0.0, alpha: 1.0))
            ctx.fill(CGRect(x: fx + 2, y: fy - 10 + wave, width: 12, height: 8))

        case .megaphoneShout:
            let mx = cx + dir * 18.0
            let my = cy - 4.0
            ctx.setFillColor(CGColor(srgbRed: 1.0, green: 0.30, blue: 0.45, alpha: 1.0))
            ctx.fill(CGRect(x: mx - 4, y: my, width: 10, height: 6))
            let ringShift = CGFloat((phase * 18.0).truncatingRemainder(dividingBy: 12.0))
            ctx.setFillColor(CGColor(srgbRed: 0.0, green: 0.96, blue: 1.0, alpha: max(0.2, 1.0 - ringShift / 13.0)))
            ctx.fill(CGRect(x: mx + dir * (10.0 + ringShift), y: my - 4, width: 3, height: 14))

        case .sirenHat:
            let redActive = Int(phase * 10.0) % 2 == 0
            ctx.setFillColor(CGColor(srgbRed: 0.25, green: 0.28, blue: 0.38, alpha: 1.0))
            ctx.fill(CGRect(x: cx - 7, y: spriteY - 2, width: 14, height: 3))
            ctx.setFillColor(redActive ? CGColor(srgbRed: 1.0, green: 0.2, blue: 0.28, alpha: 1.0) : CGColor(srgbRed: 0.0, green: 0.92, blue: 1.0, alpha: 1.0))
            ctx.fill(CGRect(x: cx - 5, y: spriteY - 8, width: 10, height: 6))

        case .laserEyes:
            let eyeY = spriteY + 6.0 * px
            let beamLen: CGFloat = 40.0
            let bx = flipSprite ? (cx - beamLen - 6.0) : (cx + 6.0)
            ctx.setFillColor(CGColor(srgbRed: 1.0, green: 0.15, blue: 0.45, alpha: 0.95))
            ctx.fill(CGRect(x: bx, y: eyeY, width: beamLen, height: 3.0))
            ctx.setFillColor(CGColor(srgbRed: 1.0, green: 0.95, blue: 0.60, alpha: 1.0))
            ctx.fill(CGRect(x: bx, y: eyeY + 1.0, width: beamLen, height: 1.5))

        case .drumRoll:
            let dy = cy + 12.0
            ctx.setFillColor(CGColor(srgbRed: 0.95, green: 0.25, blue: 0.55, alpha: 1.0))
            ctx.fill(CGRect(x: cx - 10, y: dy, width: 20, height: 9))
            ctx.setFillColor(CGColor(srgbRed: 0.95, green: 0.95, blue: 1.0, alpha: 1.0))
            ctx.fill(CGRect(x: cx - 10, y: dy, width: 20, height: 3))
            let hitL = (Int(phase * 16.0) % 2 == 0) ? CGFloat(-3.0) : CGFloat(1.0)
            ctx.setFillColor(CGColor(srgbRed: 1.0, green: 0.85, blue: 0.25, alpha: 1.0))
            ctx.fill(CGRect(x: cx - 6, y: dy - 4 + hitL, width: 3, height: 5))
            ctx.fill(CGRect(x: cx + 3, y: dy - 4 - hitL, width: 3, height: 5))

        case .knockGlass:
            let kx = cx + dir * 20.0
            let ky = cy - 4.0
            let pulse = CGFloat((phase * 16.0).truncatingRemainder(dividingBy: 10.0))
            ctx.setFillColor(CGColor(srgbRed: 1.0, green: 0.85, blue: 0.15, alpha: max(0.2, 1.0 - pulse / 11.0)))
            ctx.fill(CGRect(x: kx - pulse, y: ky - pulse, width: 4 + pulse * 2, height: 2))
            ctx.fill(CGRect(x: kx - pulse, y: ky + 4 + pulse, width: 4 + pulse * 2, height: 2))

        case .hourglassFlip:
            let hx = cx + dir * 19.0
            let hy = cy + 2.0
            ctx.setFillColor(CGColor(srgbRed: 0.95, green: 0.85, blue: 0.25, alpha: 1.0))
            ctx.fill(CGRect(x: hx - 6, y: hy - 2, width: 12, height: 2))
            ctx.fill(CGRect(x: hx - 6, y: hy + 14, width: 12, height: 2))
            ctx.setFillColor(CGColor(srgbRed: 0.0, green: 0.96, blue: 1.0, alpha: 0.85))
            ctx.fill(CGRect(x: hx - 4, y: hy, width: 8, height: 6))
            ctx.fill(CGRect(x: hx - 4, y: hy + 8, width: 8, height: 6))

        case .spotlightBeam:
            ctx.setFillColor(CGColor(srgbRed: 1.0, green: 0.95, blue: 0.45, alpha: 0.22))
            ctx.fill(CGRect(x: cx - 22, y: spriteY - 12, width: 44, height: 64))

        case .pagerBuzz:
            let pxPos = cx + dir * 18.0
            let pyPos = cy + 6.0
            ctx.setFillColor(CGColor(srgbRed: 0.20, green: 1.0, blue: 0.55, alpha: 1.0))
            ctx.fill(CGRect(x: pxPos - 6, y: pyPos, width: 12, height: 8))
            if Int(phase * 10.0) % 2 == 0 {
                ctx.setFillColor(CGColor(srgbRed: 1.0, green: 0.85, blue: 0.0, alpha: 1.0))
                ctx.fill(CGRect(x: pxPos - 8, y: pyPos - 3, width: 3, height: 3))
                ctx.fill(CGRect(x: pxPos + 5, y: pyPos - 3, width: 3, height: 3))
            }

        case .fireworksCheer, .confettiPop:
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

        case .trophyLift:
            let tx = cx + dir * 18.0
            let ty = spriteY + 4.0
            ctx.setFillColor(CGColor(srgbRed: 1.0, green: 0.82, blue: 0.10, alpha: 1.0))
            ctx.fill(CGRect(x: tx - 6, y: ty, width: 12, height: 8))
            ctx.fill(CGRect(x: tx - 2, y: ty + 8, width: 4, height: 5))
            ctx.fill(CGRect(x: tx - 5, y: ty + 13, width: 10, height: 3))

        case .matrixShades:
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
    private var hasDaemonAnim: Bool = false
    private var nextBlinkAt: Double = 2.8
    private var blinkUntil: Double = 0.0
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

        if let ch = cmd.chapter {
            canvas.chapter = ch
        }
        if let en = cmd.energy, en.isFinite {
            canvas.energy = max(0.25, min(1.0, en))
        }
        if let t = cmd.tier {
            canvas.tier = max(0, min(5, t))
        }
        if let acc = cmd.accent {
            canvas.accent = acc
        }

        if let rawTrick = cmd.trick, let parsedTrick = PetAnimation(rawValue: rawTrick) {
            canvas.currentAnim = parsedTrick
            animStartedAt = canvas.phase
            canvas.animElapsed = 0.0
            forcedTrickUntil = canvas.phase + 6.0
            animSwitchAt = forcedTrickUntil
        } else if let rawAnim = cmd.anim, let parsedAnim = PetAnimation(rawValue: rawAnim), canvas.phase >= forcedTrickUntil {
            hasDaemonAnim = true
            if parsedAnim != canvas.currentAnim {
                canvas.currentAnim = parsedAnim
                animStartedAt = canvas.phase
                canvas.animElapsed = 0.0
            }
        } else if moodChanged && canvas.phase >= forcedTrickUntil {
            pickNextAnimation(for: canvas.mood)
        }

        if isHidden && hasPosition {
            isHidden = false
            if !hasDaemonAnim && canvas.phase >= forcedTrickUntil {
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

        if nowPhase >= nextBlinkAt {
            blinkUntil = nowPhase + 0.16
            nextBlinkAt = nowPhase + Double.random(in: 2.6...6.4)
        }
        canvas.isBlinking = nowPhase < blinkUntil

        if (!hasDaemonAnim || nowPhase >= animSwitchAt) && nowPhase >= forcedTrickUntil {
            if !hasDaemonAnim && nowPhase >= animSwitchAt {
                pickNextAnimation(for: canvas.mood)
            }
        }

        let dx = targetX - currentX
        let dy = targetY - currentY
        let dist = hypot(dx, dy)

        if dist > 1.0 {
            let energyBoost = (canvas.mood == .alert || canvas.mood == .celebrate) ? 1.0 : canvas.energy
            let speed = max(dist * (0.14 + 0.12 * energyBoost), 2.8 + 2.2 * energyBoost)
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
