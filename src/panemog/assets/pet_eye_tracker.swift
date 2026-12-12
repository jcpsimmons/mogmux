import AVFoundation
import CoreVideo
import Foundation
import Vision

// MARK: - Output Types

struct CameraDescriptor: Codable {
    let id: String
    let name: String
    let isDefault: Bool
    let position: String
    let deviceType: String

    enum CodingKeys: String, CodingKey {
        case id
        case name
        case isDefault = "default"
        case position
        case deviceType = "device_type"
    }
}

struct EyeSample: Codable {
    let ts: Double
    let detected: Bool
    let gazeX: Double
    let gazeY: Double
    let nx: Double
    let ny: Double
    let headYaw: Double
    let headPitch: Double
    let headRoll: Double
    let leftEar: Double
    let rightEar: Double
    let blink: Bool
    let wink: String?
    let confidence: Double
    let faceBox: [Double]?
    let features: [Double]?

    enum CodingKeys: String, CodingKey {
        case ts
        case detected
        case gazeX = "gaze_x"
        case gazeY = "gaze_y"
        case nx
        case ny
        case headYaw = "head_yaw"
        case headPitch = "head_pitch"
        case headRoll = "head_roll"
        case leftEar = "left_ear"
        case rightEar = "right_ear"
        case blink
        case wink
        case confidence
        case faceBox = "face_box"
        case features
    }
}

// MARK: - Math & Landmark Helpers

@inline(__always)
func clamp(_ value: Double, min minVal: Double, max maxVal: Double) -> Double {
    return Swift.max(minVal, Swift.min(maxVal, value))
}

func computeEAR(points: [CGPoint]) -> Double {
    guard points.count >= 4 else { return 0.25 }
    var minX = Double.infinity
    var maxX = -Double.infinity
    var sumY = 0.0
    for pt in points {
        let x = Double(pt.x)
        let y = Double(pt.y)
        if x < minX { minX = x }
        if x > maxX { maxX = x }
        sumY += y
    }
    let width = maxX - minX
    guard width > 1e-5 else { return 0.25 }

    let meanY = sumY / Double(points.count)
    var topSum = 0.0
    var topCount = 0
    var botSum = 0.0
    var botCount = 0
    for pt in points {
        let y = Double(pt.y)
        if y >= meanY {
            topSum += y
            topCount += 1
        } else {
            botSum += y
            botCount += 1
        }
    }
    guard topCount > 0, botCount > 0 else { return 0.25 }
    let height = (topSum / Double(topCount)) - (botSum / Double(botCount))
    return clamp(height / width * 1.45, min: 0.0, max: 0.8)
}

func pupilCornerOffset(eyePoints: [CGPoint], pupilPoints: [CGPoint]) -> (dx: Double, dy: Double)? {
    guard eyePoints.count >= 2, let pupil = pupilPoints.first else { return nil }
    var leftCorner = eyePoints[0]
    var rightCorner = eyePoints[0]
    for pt in eyePoints {
        if pt.x < leftCorner.x { leftCorner = pt }
        if pt.x > rightCorner.x { rightCorner = pt }
    }
    let chordX = Double(rightCorner.x - leftCorner.x)
    let chordY = Double(rightCorner.y - leftCorner.y)
    let w = hypot(chordX, chordY)
    guard w > 1e-5 else { return nil }

    let ux = chordX / w
    let uy = chordY / w
    let vx = -uy
    let vy = ux
    let mx = Double(leftCorner.x + rightCorner.x) * 0.5
    let my = Double(leftCorner.y + rightCorner.y) * 0.5
    let rx = Double(pupil.x) - mx
    let ry = Double(pupil.y) - my

    // Normalize both axes strictly by eye corner width so squinting/blinking doesn't skew vertical offset.
    let dx = (rx * ux + ry * uy) / (w * 0.24)
    let dy = (rx * vx + ry * vy) / (w * 0.14)
    return (clamp(dx, min: -1.5, max: 1.5), clamp(dy, min: -1.5, max: 1.5))
}

func pupilNormalizedOffset(eyePoints: [CGPoint], pupilPoints: [CGPoint]) -> (dx: Double, dy: Double)? {
    return pupilCornerOffset(eyePoints: eyePoints, pupilPoints: pupilPoints)
}

// MARK: - Camera Discovery & Selection

func discoveredVideoDevices() -> [AVCaptureDevice] {
    var types: [AVCaptureDevice.DeviceType] = [.builtInWideAngleCamera]
    if #available(macOS 13.0, *) {
        types.append(.deskViewCamera)
    }
    if #available(macOS 14.0, *) {
        types.append(.continuityCamera)
        types.append(.external)
    } else {
        types.append(.externalUnknown)
    }
    let session = AVCaptureDevice.DiscoverySession(
        deviceTypes: types,
        mediaType: .video,
        position: .unspecified
    )
    return session.devices
}

func deviceTypeLabel(_ device: AVCaptureDevice) -> String {
    if device.deviceType == .builtInWideAngleCamera {
        return "built_in"
    }
    if #available(macOS 13.0, *), device.deviceType == .deskViewCamera {
        return "desk_view"
    }
    if #available(macOS 14.0, *) {
        if device.deviceType == .continuityCamera {
            return "continuity"
        }
        if device.deviceType == .external {
            return "external"
        }
    }
    return "other"
}

func cameraRank(_ device: AVCaptureDevice) -> Int {
    let lower = device.localizedName.lowercased()
    var score = 0
    if device.deviceType == .builtInWideAngleCamera {
        score += 50
    } else if #available(macOS 14.0, *), device.deviceType == .continuityCamera {
        score += 40
    } else if #available(macOS 14.0, *), device.deviceType == .external {
        score += 20
    }
    if lower.contains("studio display") || lower.contains("facetime") || lower.contains("macbook") {
        score += 35
    }
    if lower.contains("sony") || lower.contains("logi") || lower.contains("brio") || lower.contains("insta360") {
        score += 15
    }
    if #available(macOS 13.0, *), device.deviceType == .deskViewCamera {
        score -= 120
    }
    let penalizedTerms = ["desk view", "obs", "virtual", "elgato", "cam link", "capture", "ndi", "snap", "mmhmm", "reincubate"]
    for term in penalizedTerms {
        if lower.contains(term) {
            score -= 100
        }
    }
    return score
}

func positionLabel(_ pos: AVCaptureDevice.Position) -> String {
    switch pos {
    case .front: return "front"
    case .back: return "back"
    case .unspecified: return "unspecified"
    @unknown default: return "unspecified"
    }
}

func selectCamera(query: String?, from devices: [AVCaptureDevice]) -> AVCaptureDevice? {
    guard !devices.isEmpty else { return nil }
    if let q = query?.trimmingCharacters(in: .whitespacesAndNewlines), !q.isEmpty {
        let lower = q.lowercased()
        if let exact = devices.first(where: { $0.uniqueID == q || $0.localizedName.lowercased() == lower }) {
            return exact
        }
        if let sub = devices.first(where: { $0.localizedName.lowercased().contains(lower) || $0.uniqueID.lowercased().contains(lower) }) {
            return sub
        }
    }
    return devices.max(by: { cameraRank($0) < cameraRank($1) })
}

func printJSONLine<T: Encodable>(_ value: T) {
    let encoder = JSONEncoder()
    encoder.outputFormatting = []
    if let data = try? encoder.encode(value),
       let line = String(data: data, encoding: .utf8) {
        FileHandle.standardOutput.write(Data((line + "\n").utf8))
    }
}

// MARK: - Vision Eye Tracking Delegate

final class EyeTrackerRunner: NSObject, AVCaptureVideoDataOutputSampleBufferDelegate {
    private let session = AVCaptureSession()
    private let visionQueue = DispatchQueue(label: "panemog.eye.vision", qos: .userInteractive)
    private let sequenceHandler = VNSequenceRequestHandler()
    private let minInterval: CFAbsoluteTime
    private var lastAnalyzedAt: CFAbsoluteTime = 0
    private var lastMissingEmitAt: CFAbsoluteTime = 0

    // Smoothed gaze & pose state
    private var smoothGX: Double = 0.0
    private var smoothGY: Double = 0.0
    private var smoothYaw: Double = 0.0
    private var smoothPitch: Double = 0.0
    private var lastPupilX: Double = 0.0
    private var lastPupilY: Double = 0.0
    private var hasSmoothState = false

    init(fps: Double) {
        let boundedFPS = clamp(fps, min: 2.0, max: 60.0)
        self.minInterval = 1.0 / boundedFPS
        super.init()
    }

    func start(cameraQuery: String?) -> Int32 {
        let authStatus = AVCaptureDevice.authorizationStatus(for: .video)
        if authStatus == .denied || authStatus == .restricted {
            let err = ["error": "camera_permission_denied", "message": "Camera permission denied or restricted in macOS System Settings"]
            printJSONLine(err)
            return 2
        }

        if authStatus == .notDetermined {
            let sem = DispatchSemaphore(value: 0)
            var granted = false
            AVCaptureDevice.requestAccess(for: .video) { ok in
                granted = ok
                sem.signal()
            }
            sem.wait()
            if !granted {
                let err = ["error": "camera_permission_denied", "message": "User declined macOS camera permission"]
                printJSONLine(err)
                return 2
            }
        }

        let devices = discoveredVideoDevices()
        guard let device = selectCamera(query: cameraQuery, from: devices) else {
            let err = ["error": "no_camera_found", "message": "No video capture device available"]
            printJSONLine(err)
            return 3
        }

        do {
            let input = try AVCaptureDeviceInput(device: device)
            session.beginConfiguration()
            if !session.canAddInput(input) {
                session.commitConfiguration()
                printJSONLine(["error": "camera_input_failed", "message": "Cannot attach camera input"])
                return 4
            }
            session.addInput(input)
            if session.canSetSessionPreset(.hd1920x1080) {
                session.sessionPreset = .hd1920x1080
            } else if session.canSetSessionPreset(.hd1280x720) {
                session.sessionPreset = .hd1280x720
            } else {
                session.sessionPreset = .vga640x480
            }

            let output = AVCaptureVideoDataOutput()
            output.alwaysDiscardsLateVideoFrames = true
            output.videoSettings = [
                kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA
            ]
            output.setSampleBufferDelegate(self, queue: visionQueue)
            if !session.canAddOutput(output) {
                session.commitConfiguration()
                printJSONLine(["error": "camera_output_failed", "message": "Cannot attach video output"])
                return 4
            }
            session.addOutput(output)
            session.commitConfiguration()
        } catch {
            printJSONLine(["error": "camera_setup_error", "message": error.localizedDescription])
            return 4
        }

        session.startRunning()
        RunLoop.main.run()
        return 0
    }

    func stop() {
        if session.isRunning {
            session.stopRunning()
        }
    }

    func captureOutput(
        _ output: AVCaptureOutput,
        didOutput sampleBuffer: CMSampleBuffer,
        from connection: AVCaptureConnection
    ) {
        let nowMono = CFAbsoluteTimeGetCurrent()
        if nowMono - lastAnalyzedAt < minInterval {
            return
        }
        lastAnalyzedAt = nowMono

        guard let pixelBuffer = CMSampleBufferGetImageBuffer(sampleBuffer) else { return }

        let request = VNDetectFaceLandmarksRequest()
        if #available(macOS 12.0, *) {
            request.revision = VNDetectFaceLandmarksRequestRevision3
        }
        do {
            try sequenceHandler.perform([request], on: pixelBuffer, orientation: .up)
        } catch {
            return
        }

        let ts = Date().timeIntervalSince1970
        guard let faces = request.results,
              let face = faces.max(by: { ($0.boundingBox.width * $0.boundingBox.height) < ($1.boundingBox.width * $1.boundingBox.height) })
        else {
            if nowMono - lastMissingEmitAt >= 0.5 {
                lastMissingEmitAt = nowMono
                let sample = EyeSample(
                    ts: ts,
                    detected: false,
                    gazeX: smoothGX,
                    gazeY: smoothGY,
                    nx: clamp((smoothGX + 1.0) * 0.5, min: 0.0, max: 1.0),
                    ny: clamp((1.0 - smoothGY) * 0.5, min: 0.0, max: 1.0),
                    headYaw: smoothYaw,
                    headPitch: smoothPitch,
                    headRoll: 0.0,
                    leftEar: 0.0,
                    rightEar: 0.0,
                    blink: false,
                    wink: nil,
                    confidence: 0.0,
                    faceBox: nil,
                    features: nil
                )
                printJSONLine(sample)
            }
            return
        }

        // Convert Vision roll; compute continuous yaw/pitch from landmark ratios (not quantized 45 deg Vision steps).
        let fallbackYawDeg = -(face.yaw?.doubleValue ?? 0.0) * (180.0 / .pi)
        let rawRollDeg = (face.roll?.doubleValue ?? 0.0) * (180.0 / .pi)
        let fallbackPitchDeg: Double
        if #available(macOS 12.0, *) {
            fallbackPitchDeg = -(face.pitch?.doubleValue ?? 0.0) * (180.0 / .pi)
        } else {
            fallbackPitchDeg = 0.0
        }

        var leftEar = 0.28
        var rightEar = 0.28
        var pupilDX = 0.0
        var pupilDY = 0.0
        var pupilSamples = 0
        var leftEyeCenter: (x: Double, y: Double)? = nil
        var rightEyeCenter: (x: Double, y: Double)? = nil
        var noseMid: (x: Double, y: Double)? = nil

        if let lm = face.landmarks {
            if let le = lm.leftEye {
                let pts = le.normalizedPoints
                leftEar = computeEAR(points: pts)
                if !pts.isEmpty {
                    let sx = pts.reduce(0.0) { $0 + Double($1.x) } / Double(pts.count)
                    let sy = pts.reduce(0.0) { $0 + Double($1.y) } / Double(pts.count)
                    leftEyeCenter = (sx, sy)
                }
                if let lp = lm.leftPupil, let off = pupilCornerOffset(eyePoints: pts, pupilPoints: lp.normalizedPoints) {
                    pupilDX += off.dx
                    pupilDY += off.dy
                    pupilSamples += 1
                }
            }
            if let re = lm.rightEye {
                let pts = re.normalizedPoints
                rightEar = computeEAR(points: pts)
                if !pts.isEmpty {
                    let sx = pts.reduce(0.0) { $0 + Double($1.x) } / Double(pts.count)
                    let sy = pts.reduce(0.0) { $0 + Double($1.y) } / Double(pts.count)
                    rightEyeCenter = (sx, sy)
                }
                if let rp = lm.rightPupil, let off = pupilCornerOffset(eyePoints: pts, pupilPoints: rp.normalizedPoints) {
                    pupilDX += off.dx
                    pupilDY += off.dy
                    pupilSamples += 1
                }
            }
            if let nosePts = lm.nose?.normalizedPoints ?? lm.noseCrest?.normalizedPoints, !nosePts.isEmpty {
                let nxSum = nosePts.reduce(0.0) { $0 + Double($1.x) } / Double(nosePts.count)
                let nySum = nosePts.reduce(0.0) { $0 + Double($1.y) } / Double(nosePts.count)
                noseMid = (nxSum, nySum)
            }
        }

        if pupilSamples > 0 {
            pupilDX /= Double(pupilSamples)
            pupilDY /= Double(pupilSamples)
        }

        let closedThresh = 0.165
        let openThresh = 0.21
        let freezeThresh = 0.19
        let leftClosed = leftEar < closedThresh
        let rightClosed = rightEar < closedThresh
        let blink = leftClosed && rightClosed
        var wink: String? = nil
        if leftClosed && rightEar >= openThresh {
            wink = "left"
        } else if rightClosed && leftEar >= openThresh {
            wink = "right"
        }

        // Mirrored horizontal axis: camera image +x corresponds to screen-left, so negate image pupilDX.
        let curMirroredPupilX = clamp(-pupilDX, min: -1.5, max: 1.5)
        let curPupilY = clamp(pupilDY, min: -1.5, max: 1.5)
        if !blink && leftEar >= freezeThresh && rightEar >= freezeThresh && pupilSamples > 0 {
            lastPupilX = curMirroredPupilX
            lastPupilY = curPupilY
        }
        let mirroredPupilX = lastPupilX
        let stablePupilY = lastPupilY

        var lmYaw = fallbackYawDeg / 45.0
        var lmPitch = fallbackPitchDeg / 45.0
        var invIodDelta = 0.0
        if let lc = leftEyeCenter, let rc = rightEyeCenter, let nm = noseMid {
            let eyeMidX = (lc.x + rc.x) * 0.5
            let eyeMidY = (lc.y + rc.y) * 0.5
            let iod = max(hypot(rc.x - lc.x, rc.y - lc.y), 1e-4)
            lmYaw = clamp(-((nm.x - eyeMidX) / iod), min: -1.5, max: 1.5)
            lmPitch = clamp(0.38 - ((eyeMidY - nm.y) / iod), min: -1.5, max: 1.5)
            let iodImg = hypot(
                (rc.x - lc.x) * Double(face.boundingBox.width),
                (rc.y - lc.y) * Double(face.boundingBox.height)
            )
            invIodDelta = clamp((0.08 / max(iodImg, 0.015)) - 1.0, min: -0.75, max: 1.5)
        } else {
            let approxIod = Double(face.boundingBox.width) * 0.35
            invIodDelta = clamp((0.08 / max(approxIod, 0.015)) - 1.0, min: -0.75, max: 1.5)
        }

        let faceCenterMirroredX = clamp(((1.0 - Double(face.boundingBox.midX)) - 0.5) * 2.4, min: -1.0, max: 1.0)
        let faceCenterY = clamp((Double(face.boundingBox.midY) - 0.5) * 2.4, min: -1.0, max: 1.0)
        let rollRad = clamp(rawRollDeg * (.pi / 180.0), min: -0.75, max: 0.75)
        let contYawDeg = lmYaw * 45.0
        let contPitchDeg = lmPitch * 45.0

        let rawGX = clamp(0.75 * mirroredPupilX + 1.15 * lmYaw + 0.25 * faceCenterMirroredX, min: -1.0, max: 1.0)
        let rawGY = clamp(0.95 * stablePupilY + 1.05 * lmPitch + 0.25 * faceCenterY, min: -1.0, max: 1.0)

        if !hasSmoothState {
            smoothGX = rawGX
            smoothGY = rawGY
            smoothYaw = contYawDeg
            smoothPitch = contPitchDeg
            hasSmoothState = true
        } else {
            let alpha = 0.68
            smoothGX += (rawGX - smoothGX) * alpha
            smoothGY += (rawGY - smoothGY) * alpha
            smoothYaw += (contYawDeg - smoothYaw) * 0.62
            smoothPitch += (contPitchDeg - smoothPitch) * 0.62
        }

        let box = face.boundingBox
        let feat = [
            (mirroredPupilX * 100000).rounded() / 100000,
            (stablePupilY * 100000).rounded() / 100000,
            (lmYaw * 100000).rounded() / 100000,
            (lmPitch * 100000).rounded() / 100000,
            (faceCenterMirroredX * 100000).rounded() / 100000,
            (faceCenterY * 100000).rounded() / 100000,
            (invIodDelta * 100000).rounded() / 100000,
            (rollRad * 100000).rounded() / 100000,
        ]
        let sample = EyeSample(
            ts: ts,
            detected: true,
            gazeX: smoothGX,
            gazeY: smoothGY,
            nx: clamp((smoothGX + 1.0) * 0.5, min: 0.0, max: 1.0),
            ny: clamp((1.0 - smoothGY) * 0.5, min: 0.0, max: 1.0),
            headYaw: smoothYaw,
            headPitch: smoothPitch,
            headRoll: rawRollDeg,
            leftEar: leftEar,
            rightEar: rightEar,
            blink: blink,
            wink: wink,
            confidence: Double(face.confidence),
            faceBox: [Double(box.origin.x), Double(box.origin.y), Double(box.width), Double(box.height)],
            features: feat
        )
        printJSONLine(sample)
    }
}

// MARK: - CLI Entry Point

func parseArgs() -> (listCameras: Bool, selfTest: Bool, camera: String?, fps: Double) {
    let args = CommandLine.arguments
    var listCameras = false
    var selfTest = false
    var camera: String? = nil
    var fps = 24.0

    var i = 1
    while i < args.count {
        let arg = args[i]
        switch arg {
        case "--list-cameras":
            listCameras = true
        case "--self-test":
            selfTest = true
        case "--camera":
            if i + 1 < args.count {
                camera = args[i + 1]
                i += 1
            }
        case "--fps":
            if i + 1 < args.count, let parsed = Double(args[i + 1]) {
                fps = parsed
                i += 1
            }
        default:
            break
        }
        i += 1
    }
    return (listCameras, selfTest, camera, fps)
}

func runSelfTest() -> Int32 {
    let req = VNDetectFaceLandmarksRequest()
    if #available(macOS 12.0, *) {
        req.revision = VNDetectFaceLandmarksRequestRevision3
    }
    let openEye: [CGPoint] = [
        CGPoint(x: 0.0, y: 0.5),
        CGPoint(x: 0.25, y: 0.7),
        CGPoint(x: 0.75, y: 0.7),
        CGPoint(x: 1.0, y: 0.5),
        CGPoint(x: 0.75, y: 0.3),
        CGPoint(x: 0.25, y: 0.3),
    ]
    let closedEye: [CGPoint] = [
        CGPoint(x: 0.0, y: 0.5),
        CGPoint(x: 0.25, y: 0.52),
        CGPoint(x: 0.75, y: 0.52),
        CGPoint(x: 1.0, y: 0.5),
        CGPoint(x: 0.75, y: 0.48),
        CGPoint(x: 0.25, y: 0.48),
    ]
    let openEAR = computeEAR(points: openEye)
    let closedEAR = computeEAR(points: closedEye)
    let pupilOff = pupilNormalizedOffset(eyePoints: openEye, pupilPoints: [CGPoint(x: 0.70, y: 0.50)])
    let ok = openEAR > 0.25 && closedEAR < 0.12 && pupilOff != nil
    let report: [String: Any] = [
        "ok": ok,
        "self_test": true,
        "vision_revision": req.revision,
        "open_ear": openEAR,
        "closed_ear": closedEAR,
        "pupil_dx": pupilOff?.dx ?? 0.0,
    ]
    if let data = try? JSONSerialization.data(withJSONObject: report, options: []),
       let text = String(data: data, encoding: .utf8) {
        FileHandle.standardOutput.write(Data((text + "\n").utf8))
    }
    return ok ? 0 : 1
}

let opts = parseArgs()

if opts.selfTest {
    exit(runSelfTest())
}

if opts.listCameras {
    let devices = discoveredVideoDevices()
    let best = selectCamera(query: opts.camera, from: devices)
    let list = devices.map { dev in
        CameraDescriptor(
            id: dev.uniqueID,
            name: dev.localizedName,
            isDefault: dev.uniqueID == best?.uniqueID,
            position: positionLabel(dev.position),
            deviceType: deviceTypeLabel(dev)
        )
    }
    printJSONLine(list)
    exit(0)
}

let runner = EyeTrackerRunner(fps: opts.fps)
signal(SIGTERM) { _ in
    exit(0)
}
signal(SIGINT) { _ in
    exit(0)
}

let code = runner.start(cameraQuery: opts.camera)
exit(code)
