#!/usr/bin/env python3
"""SOTA monocular 3D neural + geometric eye tracker for CyberPet (`panemog`).

Pipeline:
  1. MediaPipe FaceLandmarker (VIDEO mode): 478 3D landmarks, 10 iris landmarks,
     4x4 metric facial transformation matrix, and 52 ARKit blendshapes.
  2. ResNet-34 L2CS-Net ONNX (Gaze360): 90-bin softmax expectation for 3D gaze
     ray (yaw, pitch) from tight 448x448 normalized face crops.
  3. 3D ray-plane screen intersection + One-Euro depth filter + multi-modal
     10-D feature vector emitted as JSON-lines compatible with `panemog.pet`.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import math
import os
import signal
import sys
import threading
import time
from pathlib import Path
from typing import Any


def _clamp(val: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, float(val)))


class _OneEuro:
    """Minimal adaptive 1-Euro low-pass filter for smooth 3D head origin."""

    def __init__(self, min_cutoff: float = 1.2, beta: float = 0.4, d_cutoff: float = 1.0) -> None:
        self.min_cutoff = float(min_cutoff)
        self.beta = float(beta)
        self.d_cutoff = float(d_cutoff)
        self._x: float | None = None
        self._dx: float = 0.0
        self._t: float | None = None

    @staticmethod
    def _alpha(dt: float, cutoff: float) -> float:
        tau = 1.0 / (2.0 * math.pi * max(1e-4, cutoff))
        return 1.0 / (1.0 + tau / dt)

    def filter(self, val: float, t: float) -> float:
        x = float(val)
        if self._x is None or self._t is None:
            self._x = x
            self._dx = 0.0
            self._t = t
            return x
        dt = max(1e-3, min(0.5, t - self._t))
        self._t = t
        dx = (x - self._x) / dt
        a_d = self._alpha(dt, self.d_cutoff)
        self._dx = a_d * dx + (1.0 - a_d) * self._dx
        cutoff = self.min_cutoff + self.beta * abs(self._dx)
        a_x = self._alpha(dt, cutoff)
        self._x = a_x * x + (1.0 - a_x) * self._x
        return self._x


def _default_models_dir() -> Path:
    base = Path(os.environ.get("XDG_CACHE_HOME") or (Path.home() / ".cache")) / "panemog"
    return base / "eye-models"


_AVOID_CAM_KEYWORDS = ("obs", "virtual", "imaging edge", "continuity", "desk view", "iphone")


def _discover_avfoundation_devices(include_continuity: bool = False) -> list[Any]:
    if sys.platform != "darwin":
        return []
    import AVFoundation

    dev_types = [AVFoundation.AVCaptureDeviceTypeBuiltInWideAngleCamera]
    ext_type = getattr(AVFoundation, "AVCaptureDeviceTypeExternal", None) or getattr(
        AVFoundation, "AVCaptureDeviceTypeExternalUnknown", None
    )
    if ext_type is not None:
        dev_types.append(ext_type)
    if include_continuity:
        cont_type = getattr(AVFoundation, "AVCaptureDeviceTypeContinuityCamera", None)
        if cont_type is not None:
            dev_types.append(cont_type)

    session = AVFoundation.AVCaptureDeviceDiscoverySession.discoverySessionWithDeviceTypes_mediaType_position_(
        dev_types,
        AVFoundation.AVMediaTypeVideo,
        AVFoundation.AVCaptureDevicePositionUnspecified,
    )
    return list(session.devices() or [])


def _pick_avfoundation_device(camera_arg: str | None = None) -> tuple[Any | None, list[Any]]:
    import AVFoundation

    raw = (camera_arg or "").strip()
    devices = _discover_avfoundation_devices(include_continuity=bool(raw))
    if raw:
        low = raw.lower()
        for d in devices:
            if str(d.uniqueID()).lower() == low or low in str(d.localizedName()).lower():
                return d, devices
        if raw.isdigit():
            idx = int(raw)
            if 0 <= idx < len(devices):
                return devices[idx], devices

    built_in_type = AVFoundation.AVCaptureDeviceTypeBuiltInWideAngleCamera
    for d in devices:
        name = str(d.localizedName()).lower()
        if str(d.deviceType()) == str(built_in_type) and not any(a in name for a in _AVOID_CAM_KEYWORDS):
            return d, devices

    for kw in ("studio display", "facetime", "built-in", "macbook"):
        for d in devices:
            name = str(d.localizedName()).lower()
            if kw in name and not any(a in name for a in _AVOID_CAM_KEYWORDS):
                return d, devices

    default_dev = AVFoundation.AVCaptureDevice.defaultDeviceWithMediaType_(AVFoundation.AVMediaTypeVideo)
    if default_dev is not None:
        dname = str(default_dev.localizedName()).lower()
        if not any(a in dname for a in _AVOID_CAM_KEYWORDS):
            return default_dev, devices

    for d in devices:
        if not any(a in str(d.localizedName()).lower() for a in _AVOID_CAM_KEYWORDS):
            return d, devices
    return (devices[0] if devices else default_dev), devices


def _list_cameras() -> list[dict[str, Any]]:
    if sys.platform == "darwin":
        try:
            chosen, devices = _pick_avfoundation_device(None)
            chosen_uid = str(chosen.uniqueID()) if chosen is not None else ""
            if devices:
                return [
                    {
                        "id": str(d.uniqueID()),
                        "name": str(d.localizedName()),
                        "default": bool(chosen_uid and str(d.uniqueID()) == chosen_uid),
                        "position": "front",
                        "device_type": str(d.deviceType()),
                    }
                    for d in devices
                ]
        except Exception:
            pass
    return [{"id": "0", "name": "Default Camera", "default": True, "position": "front", "device_type": "opencv"}]


def _resolve_camera_index(camera_arg: str | None) -> tuple[int, str]:
    raw = (camera_arg or "").strip()
    if not raw:
        return 0, "Default Camera"
    if raw.isdigit():
        return int(raw), f"Camera {raw}"
    cams = _list_cameras()
    low = raw.lower()
    for idx, cam in enumerate(cams):
        if str(cam.get("id") or "").lower() == low or low in str(cam.get("name") or "").lower():
            return idx, str(cam.get("name") or f"Camera {idx}")
    return 0, "Default Camera"


class _AVFoundationCapture:
    """Direct macOS AVFoundation capture bound to an exact ``AVCaptureDevice``."""

    def __init__(self, camera_arg: str | None = None) -> None:
        import AVFoundation
        import CoreMedia
        import Foundation
        import Quartz
        import numpy as np
        import objc

        auth_status = AVFoundation.AVCaptureDevice.authorizationStatusForMediaType_(AVFoundation.AVMediaTypeVideo)
        if auth_status in (1, 2):
            raise PermissionError("camera_permission_denied")

        device, _all_devs = _pick_avfoundation_device(camera_arg)
        if device is None:
            raise FileNotFoundError("no_camera_found")

        self.device_name = str(device.localizedName())
        self.device_id = str(device.uniqueID())

        cv = ctypes.CDLL("/System/Library/Frameworks/CoreVideo.framework/CoreVideo")
        cv.CVPixelBufferLockBaseAddress.argtypes = [ctypes.c_void_p, ctypes.c_uint64]
        cv.CVPixelBufferLockBaseAddress.restype = ctypes.c_int32
        cv.CVPixelBufferUnlockBaseAddress.argtypes = [ctypes.c_void_p, ctypes.c_uint64]
        cv.CVPixelBufferUnlockBaseAddress.restype = ctypes.c_int32
        cv.CVPixelBufferGetBaseAddress.argtypes = [ctypes.c_void_p]
        cv.CVPixelBufferGetBaseAddress.restype = ctypes.c_void_p
        cv.CVPixelBufferGetBytesPerRow.argtypes = [ctypes.c_void_p]
        cv.CVPixelBufferGetBytesPerRow.restype = ctypes.c_size_t
        cv.CVPixelBufferGetWidth.argtypes = [ctypes.c_void_p]
        cv.CVPixelBufferGetWidth.restype = ctypes.c_size_t
        cv.CVPixelBufferGetHeight.argtypes = [ctypes.c_void_p]
        cv.CVPixelBufferGetHeight.restype = ctypes.c_size_t

        libsystem = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
        libsystem.dispatch_queue_create.argtypes = [ctypes.c_char_p, ctypes.c_void_p]
        libsystem.dispatch_queue_create.restype = ctypes.c_void_p

        self._lock = threading.Lock()
        self._event = threading.Event()
        self._latest_bgr: Any = None
        self._opened = False
        parent = self

        proto = getattr(AVFoundation, "AVCaptureVideoDataOutputSampleBufferDelegate", None)
        bases = (Foundation.NSObject, proto) if proto is not None else (Foundation.NSObject,)

        class _AVFrameDelegate(*bases):  # type: ignore[misc]
            def captureOutput_didOutputSampleBuffer_fromConnection_(self, _output, sample_buffer, _connection) -> None:
                try:
                    pb = CoreMedia.CMSampleBufferGetImageBuffer(sample_buffer)
                    if pb is None:
                        return
                    pb_ptr = objc.pyobjc_id(pb)
                    if cv.CVPixelBufferLockBaseAddress(pb_ptr, 1) != 0:
                        return
                    try:
                        base_ptr = cv.CVPixelBufferGetBaseAddress(pb_ptr)
                        bpr = int(cv.CVPixelBufferGetBytesPerRow(pb_ptr))
                        w = int(cv.CVPixelBufferGetWidth(pb_ptr))
                        h = int(cv.CVPixelBufferGetHeight(pb_ptr))
                        if not base_ptr or w <= 0 or h <= 0 or bpr < w * 4:
                            return
                        raw_bytes = ctypes.string_at(base_ptr, bpr * h)
                        bgra = np.frombuffer(raw_bytes, dtype=np.uint8).reshape((h, bpr))[:, : w * 4].reshape((h, w, 4))
                        bgr = np.ascontiguousarray(bgra[:, :, :3])
                    finally:
                        cv.CVPixelBufferUnlockBaseAddress(pb_ptr, 1)
                    with parent._lock:
                        parent._latest_bgr = bgr
                    parent._event.set()
                except Exception:
                    pass

        session = AVFoundation.AVCaptureSession.alloc().init()
        session.beginConfiguration()
        preset_720p = getattr(AVFoundation, "AVCaptureSessionPreset1280x720", None)
        if preset_720p is not None and session.canSetSessionPreset_(preset_720p):
            session.setSessionPreset_(preset_720p)

        inp, err = AVFoundation.AVCaptureDeviceInput.deviceInputWithDevice_error_(device, None)
        if inp is None or not session.canAddInput_(inp):
            raise RuntimeError(f"camera_input_failed:{err}")
        session.addInput_(inp)

        output = AVFoundation.AVCaptureVideoDataOutput.alloc().init()
        output.setVideoSettings_(
            {Quartz.kCVPixelBufferPixelFormatTypeKey: Quartz.kCVPixelFormatType_32BGRA}
        )
        output.setAlwaysDiscardsLateVideoFrames_(True)

        q_ptr = libsystem.dispatch_queue_create(b"panemog.eye.sota.cam", None)
        self._queue = objc.objc_object(c_void_p=q_ptr)
        self._delegate = _AVFrameDelegate.alloc().init()
        output.setSampleBufferDelegate_queue_(self._delegate, self._queue)
        if not session.canAddOutput_(output):
            raise RuntimeError("camera_output_failed")
        session.addOutput_(output)
        session.commitConfiguration()

        self._session = session
        self._output = output
        self._input = inp
        session.startRunning()
        self._opened = True

    def isOpened(self) -> bool:
        return bool(self._opened)

    def read(self, timeout: float = 1.5) -> tuple[bool, Any]:
        if not self._opened:
            return False, None
        if not self._event.wait(timeout=timeout):
            return False, None
        with self._lock:
            self._event.clear()
            frame = self._latest_bgr
            self._latest_bgr = None
        if frame is None:
            return False, None
        return True, frame

    def release(self) -> None:
        self._opened = False
        try:
            self._session.stopRunning()
        except Exception:
            pass


def _create_onnx_session(model_path: Path):
    import onnxruntime as ort

    sess_opts = ort.SessionOptions()
    sess_opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    sess_opts.intra_op_num_threads = max(1, min(6, (os.cpu_count() or 4)))

    preferred = ["CoreMLExecutionProvider", "CPUExecutionProvider"]
    try:
        available = set(ort.get_available_providers())
        providers = [p for p in preferred if p in available] or ["CPUExecutionProvider"]
        return ort.InferenceSession(str(model_path), sess_options=sess_opts, providers=providers)
    except Exception:
        return ort.InferenceSession(str(model_path), sess_options=sess_opts, providers=["CPUExecutionProvider"])


def _run_self_test(models_dir: Path) -> int:
    import cv2  # noqa: F401
    import mediapipe as mp
    import numpy as np
    import onnxruntime as ort  # noqa: F401

    landmarker_path = models_dir / "face_landmarker.task"
    gaze_onnx_path = models_dir / "resnet34_gaze.onnx"
    if not landmarker_path.is_file():
        print(json.dumps({"ok": False, "error": f"missing_model:{landmarker_path}"}))
        return 2
    if not gaze_onnx_path.is_file():
        print(json.dumps({"ok": False, "error": f"missing_model:{gaze_onnx_path}"}))
        return 2

    # Verify FaceLandmarker instantiation
    base_opts = mp.tasks.BaseOptions(model_asset_path=str(landmarker_path))
    opts = mp.tasks.vision.FaceLandmarkerOptions(
        base_options=base_opts,
        running_mode=mp.tasks.vision.RunningMode.VIDEO,
        num_faces=1,
        output_face_blendshapes=True,
        output_facial_transformation_matrixes=True,
    )
    landmarker = mp.tasks.vision.FaceLandmarker.create_from_options(opts)
    try:
        dummy_rgb = np.zeros((480, 640, 3), dtype=np.uint8)
        mp_img = mp.Image(image_format=mp.ImageFormat.SRGB, data=dummy_rgb)
        _ = landmarker.detect_for_video(mp_img, 1)
    finally:
        landmarker.close()

    sess = _create_onnx_session(gaze_onnx_path)
    input_name = sess.get_inputs()[0].name
    output_names = [o.name for o in sess.get_outputs()]
    dummy_in = np.zeros((1, 3, 448, 448), dtype=np.float32)

    # Warmup + measure single-frame latency
    sess.run(output_names, {input_name: dummy_in})
    t0 = time.perf_counter()
    runs = 5
    for _ in range(runs):
        outs = sess.run(output_names, {input_name: dummy_in})
    infer_ms = ((time.perf_counter() - t0) * 1000.0) / runs

    if len(outs) < 2 or outs[0].shape[-1] != 90:
        print(json.dumps({"ok": False, "error": "unexpected_onnx_outputs"}))
        return 2

    print(
        json.dumps(
            {
                "ok": True,
                "engine": "sota",
                "self_test": True,
                "providers": sess.get_providers(),
                "infer_ms": round(infer_ms, 2),
                "models_dir": str(models_dir),
            }
        )
    )
    return 0


def _rot_mat_to_euler(mat) -> tuple[float, float, float]:
    """Extract (yaw_rad, pitch_rad, roll_rad) from upper-left 3x3 rotation matrix."""
    r00, r01, r02 = float(mat[0][0]), float(mat[0][1]), float(mat[0][2])
    r10, r11, r12 = float(mat[1][0]), float(mat[1][1]), float(mat[1][2])
    r20, r21, r22 = float(mat[2][0]), float(mat[2][1]), float(mat[2][2])
    sy = math.hypot(r00, r10)
    if sy > 1e-6:
        pitch = math.atan2(-r20, sy)
        yaw = math.atan2(r10, r00) if abs(r21) < 1e-6 else math.atan2(r21, r22)
        roll = math.atan2(r10, r00)
        # Standard YXZ intrinsic camera head pose:
        yaw = math.atan2(-r02, math.hypot(r00, r01))
        pitch = math.atan2(r12, r22)
        roll = math.atan2(r01, r00)
    else:
        pitch = math.atan2(-r12, r11)
        yaw = 0.0
        roll = 0.0
    return (
        _clamp(yaw, -1.2, 1.2),
        _clamp(pitch, -1.2, 1.2),
        _clamp(roll, -1.2, 1.2),
    )


def _iris_corner_offset(
    landmarks,
    corner_a: int,
    corner_b: int,
    iris_idx: int,
    iod: float | None = None,
) -> tuple[float, float]:
    ax, ay = float(landmarks[corner_a].x), float(landmarks[corner_a].y)
    bx, by = float(landmarks[corner_b].x), float(landmarks[corner_b].y)
    ix, iy = float(landmarks[iris_idx].x), float(landmarks[iris_idx].y)
    cx = bx - ax
    cy = by - ay
    w = math.hypot(cx, cy)
    if w < 1e-5:
        return (0.0, 0.0)
    ux, uy = cx / w, cy / w
    vx, vy = -uy, ux
    mid_x = (ax + bx) * 0.5
    mid_y = (ay + by) * 0.5
    dx_eye = ix - mid_x
    dy_eye = iy - mid_y
    rel_x = (dx_eye * ux + dy_eye * uy) / (w * 0.25)
    # Use symmetric inter-ocular distance (IOD) for vertical scale to avoid yaw foreshortening
    denom_y = (float(iod) * 0.042) if (iod is not None and float(iod) > 1e-4) else (w * 0.14)
    rel_y = (dx_eye * vx + dy_eye * vy) / max(1e-5, denom_y)
    return (_clamp(rel_x, -1.5, 1.5), _clamp(rel_y, -1.5, 1.5))


def _emit(obj: dict[str, Any]) -> None:
    try:
        sys.stdout.write(json.dumps(obj, separators=(",", ":")) + "\n")
        sys.stdout.flush()
    except BrokenPipeError:
        sys.exit(0)


def _run_capture_loop(args: argparse.Namespace, models_dir: Path) -> int:
    import cv2
    import mediapipe as mp
    import numpy as np

    landmarker_path = models_dir / "face_landmarker.task"
    gaze_onnx_path = models_dir / "resnet34_gaze.onnx"
    if not landmarker_path.is_file() or not gaze_onnx_path.is_file():
        _emit({"error": "sota_models_missing"})
        return 2

    cap: Any
    if sys.platform == "darwin":
        try:
            cap = _AVFoundationCapture(args.camera)
            sys.stderr.write(f"panemog-eye-sota: opening camera={cap.device_name!r} (id={cap.device_id})\n")
            sys.stderr.flush()
        except PermissionError:
            _emit({"error": "camera_permission_denied"})
            return 1
        except FileNotFoundError:
            _emit({"error": "no_camera_found"})
            return 1
        except Exception as exc:
            _emit({"error": f"camera_open_failed:{exc}"})
            return 1
    else:
        cam_idx, cam_name = _resolve_camera_index(args.camera)
        sys.stderr.write(f"panemog-eye-sota: opening camera[{cam_idx}]={cam_name!r}\n")
        sys.stderr.flush()
        cap = cv2.VideoCapture(cam_idx)
        if not cap.isOpened():
            _emit({"error": "no_camera_found"})
            return 1
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
        cap.set(cv2.CAP_PROP_FPS, 30)

    base_opts = mp.tasks.BaseOptions(model_asset_path=str(landmarker_path))
    opts = mp.tasks.vision.FaceLandmarkerOptions(
        base_options=base_opts,
        running_mode=mp.tasks.vision.RunningMode.VIDEO,
        num_faces=1,
        output_face_blendshapes=True,
        output_facial_transformation_matrixes=True,
        min_face_detection_confidence=0.35,
        min_face_presence_confidence=0.35,
        min_tracking_confidence=0.35,
    )
    landmarker = mp.tasks.vision.FaceLandmarker.create_from_options(opts)
    sess = _create_onnx_session(gaze_onnx_path)
    input_name = sess.get_inputs()[0].name
    output_names = [o.name for o in sess.get_outputs()]

    idx_tensor = np.arange(90, dtype=np.float32)
    mean_rgb = np.array([0.485, 0.456, 0.406], dtype=np.float32)
    std_rgb = np.array([0.229, 0.224, 0.225], dtype=np.float32)

    ox_filt = _OneEuro(1.2, 0.4)
    oy_filt = _OneEuro(1.2, 0.4)
    oz_filt = _OneEuro(0.9, 0.25)
    pitch_filt = _OneEuro(1.8, 1.6)
    iris_y_filt = _OneEuro(1.6, 1.2)

    stop_flag = [False]

    def _on_sig(_signum, _frame) -> None:
        stop_flag[0] = True

    signal.signal(signal.SIGTERM, _on_sig)
    signal.signal(signal.SIGINT, _on_sig)

    fps = _clamp(float(args.fps or 24.0), 2.0, 60.0)
    interval = 1.0 / fps
    max_frames = int(args.max_frames or 0)
    emitted = 0

    freeze_frames = 0
    last_good_yaw = 0.0
    last_good_pitch = 0.0
    last_good_iris = (0.0, 0.0)
    last_good_blend = (0.0, 0.0)
    last_timestamp_ms = 0
    start_mono = time.monotonic()
    no_frame_streak = 0

    try:
        while not stop_flag[0]:
            t_loop = time.monotonic()
            ok, bgr = cap.read()
            if not ok or bgr is None:
                no_frame_streak += 1
                if no_frame_streak >= 45:
                    _emit({"error": "camera_read_failed"})
                    break
                time.sleep(0.03)
                continue
            no_frame_streak = 0

            # Mirror horizontal axis so moving right visually matches +x on screen
            bgr = cv2.flip(bgr, 1)
            rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
            h_img, w_img = rgb.shape[:2]

            now_ms = int((time.monotonic() - start_mono) * 1000.0) + 1
            if now_ms <= last_timestamp_ms:
                now_ms = last_timestamp_ms + 1
            last_timestamp_ms = now_ms

            if w_img > 960:
                mp_rgb = cv2.resize(rgb, (960, max(1, int(round(h_img * (960.0 / w_img))))), interpolation=cv2.INTER_AREA)
            else:
                mp_rgb = rgb
            mp_img = mp.Image(image_format=mp.ImageFormat.SRGB, data=mp_rgb)
            res = landmarker.detect_for_video(mp_img, now_ms)
            ts = round(time.time(), 4)

            if not res.face_landmarks:
                _emit(
                    {
                        "ts": ts,
                        "detected": False,
                        "engine": "sota",
                        "gaze_x": 0.0,
                        "gaze_y": 0.0,
                        "nx": 0.5,
                        "ny": 0.5,
                        "head_yaw": 0.0,
                        "head_pitch": 0.0,
                        "head_roll": 0.0,
                        "left_ear": 0.3,
                        "right_ear": 0.3,
                        "blink": False,
                        "wink": None,
                        "confidence": 0.0,
                    }
                )
                emitted += 1
            else:
                lms = res.face_landmarks[0]
                xs = [float(p.x) for p in lms[:468]]
                ys = [float(p.y) for p in lms[:468]]
                x_min, x_max = min(xs), max(xs)
                y_min, y_max = min(ys), max(ys)
                bw = max(0.05, x_max - x_min)
                bh = max(0.05, y_max - y_min)

                # Tight normalized face box (slightly taller above brow for L2CS-Net framing)
                cx1 = max(0, int((x_min - 0.16 * bw) * w_img))
                cy1 = max(0, int((y_min - 0.24 * bh) * h_img))
                cx2 = min(w_img, int((x_max + 0.16 * bw) * w_img))
                cy2 = min(h_img, int((y_max + 0.12 * bh) * h_img))
                if (cx2 - cx1) < 24 or (cy2 - cy1) < 24:
                    cx1, cy1, cx2, cy2 = 0, 0, w_img, h_img

                crop_rgb = rgb[cy1:cy2, cx1:cx2]
                resized = cv2.resize(crop_rgb, (448, 448), interpolation=cv2.INTER_LINEAR)
                tensor = (resized.astype(np.float32) / 255.0 - mean_rgb) / std_rgb
                tensor = np.expand_dims(np.transpose(tensor, (2, 0, 1)), axis=0).astype(np.float32)

                outs = sess.run(output_names, {input_name: tensor})
                yaw_logits = outs[0]
                pitch_logits = outs[1]

                ye = np.exp(yaw_logits - np.max(yaw_logits, axis=1, keepdims=True))
                yp = ye / ye.sum(axis=1, keepdims=True)
                pe = np.exp(pitch_logits - np.max(pitch_logits, axis=1, keepdims=True))
                pp = pe / pe.sum(axis=1, keepdims=True)

                yaw_deg = float(np.sum(yp * idx_tensor, axis=1)[0] * 4.0 - 180.0)
                pitch_deg = float(np.sum(pp * idx_tensor, axis=1)[0] * 4.0 - 180.0)
                cur_yaw_rad = math.radians(yaw_deg)
                cur_pitch_rad = math.radians(pitch_deg)

                # Blendshapes for clean blink gating and extra eye-muscle signal
                bs: dict[str, float] = {}
                if res.face_blendshapes:
                    for item in res.face_blendshapes[0]:
                        bs[str(item.category_name)] = float(item.score)
                blink_l = bs.get("eyeBlinkLeft", 0.0)
                blink_r = bs.get("eyeBlinkRight", 0.0)
                max_blink = max(blink_l, blink_r)
                is_blink = (blink_l > 0.45 and blink_r > 0.45) or max_blink > 0.62
                partial_blink = max_blink > 0.30
                wink = None
                if not is_blink:
                    if blink_l > 0.48 and blink_r < 0.25:
                        wink = "left"
                    elif blink_r > 0.48 and blink_l < 0.25:
                        wink = "right"

                blend_x = 0.5 * (
                    (bs.get("eyeLookOutLeft", 0.0) - bs.get("eyeLookInLeft", 0.0))
                    + (bs.get("eyeLookInRight", 0.0) - bs.get("eyeLookOutRight", 0.0))
                )
                blend_y = 0.5 * (
                    (bs.get("eyeLookUpLeft", 0.0) - bs.get("eyeLookDownLeft", 0.0))
                    + (bs.get("eyeLookUpRight", 0.0) - bs.get("eyeLookDownRight", 0.0))
                )

                # Sub-pixel iris offset inside both eye contours (468..477 when iris landmarks present)
                if len(lms) >= 478:
                    iod = math.hypot(
                        float(lms[263].x) - float(lms[33].x),
                        float(lms[263].y) - float(lms[33].y),
                    )
                    ix1, iy1 = _iris_corner_offset(lms, 33, 133, 468, iod=iod)
                    ix2, iy2 = _iris_corner_offset(lms, 362, 263, 473, iod=iod)
                    cur_iris_x = (ix1 + ix2) * 0.5
                    cur_iris_y = (iy1 + iy2) * 0.5
                else:
                    cur_iris_x, cur_iris_y = 0.0, 0.0

                if is_blink or partial_blink:
                    freeze_frames = 3
                elif freeze_frames > 0:
                    freeze_frames -= 1
                else:
                    last_good_yaw = cur_yaw_rad
                    last_good_pitch = cur_pitch_rad
                    last_good_iris = (cur_iris_x, cur_iris_y)
                    last_good_blend = (blend_x, blend_y)

                t_now = time.monotonic()
                yaw_rad = last_good_yaw
                pitch_rad = pitch_filt.filter(last_good_pitch, t_now)
                iris_x = last_good_iris[0]
                iris_y = iris_y_filt.filter(last_good_iris[1], t_now)
                bx_use, by_use = last_good_blend

                # Head pose & metric 3D eye-bridge origin (cm)
                if res.facial_transformation_matrixes:
                    mat = res.facial_transformation_matrixes[0]
                    h_yaw_rad, h_pitch_rad, h_roll_rad = _rot_mat_to_euler(mat)
                    raw_ox = _clamp(float(mat[0][3]), -45.0, 45.0)
                    raw_oy = _clamp(-float(mat[1][3]), -45.0, 45.0)
                    raw_oz = _clamp(abs(float(mat[2][3])), 25.0, 120.0)
                else:
                    h_yaw_rad, h_pitch_rad, h_roll_rad = 0.0, 0.0, 0.0
                    raw_ox = ((x_min + x_max) * 0.5 - 0.5) * 40.0
                    raw_oy = ((y_min + y_max) * 0.5 - 0.5) * 30.0
                    raw_oz = _clamp(8.5 / max(bw, 0.08), 25.0, 120.0)

                ox_cm = ox_filt.filter(raw_ox, t_now)
                oy_cm = oy_filt.filter(raw_oy, t_now)
                oz_cm = oz_filt.filter(raw_oz, t_now)

                # 3D gaze unit ray from L2CS-Net (Gaze360 convention: -z toward screen)
                dx = -math.cos(pitch_rad) * math.sin(yaw_rad)
                dy = -math.sin(pitch_rad)
                dz = -math.cos(pitch_rad) * math.cos(yaw_rad)
                t_hit = -oz_cm / min(-0.15, dz)
                hit_x_norm = _clamp((ox_cm + t_hit * dx) / 35.0, -1.5, 1.5)
                hit_y_norm = _clamp((oy_cm + t_hit * dy) / 22.0, -1.5, 1.5)

                raw_gx = _clamp(hit_x_norm * 1.15, -1.0, 1.0)
                raw_gy = _clamp(-hit_y_norm * 1.15, -1.0, 1.0)
                nx = _clamp((raw_gx + 1.0) * 0.5, 0.0, 1.0)
                ny = _clamp((1.0 - raw_gy) * 0.5, 0.0, 1.0)

                features = [
                    round(hit_x_norm, 5),
                    round(hit_y_norm, 5),
                    round(yaw_rad, 5),
                    round(pitch_rad, 5),
                    round(iris_x, 5),
                    round(iris_y, 5),
                    round(bx_use, 5),
                    round(by_use, 5),
                    round(h_yaw_rad, 5),
                    round(h_pitch_rad, 5),
                ]

                _emit(
                    {
                        "ts": ts,
                        "detected": True,
                        "engine": "sota",
                        "gaze_x": round(raw_gx, 5),
                        "gaze_y": round(raw_gy, 5),
                        "nx": round(nx, 5),
                        "ny": round(ny, 5),
                        "head_yaw": round(math.degrees(h_yaw_rad), 3),
                        "head_pitch": round(math.degrees(h_pitch_rad), 3),
                        "head_roll": round(math.degrees(h_roll_rad), 3),
                        "left_ear": round(0.32 * (1.0 - _clamp(blink_l, 0.0, 1.0)), 4),
                        "right_ear": round(0.32 * (1.0 - _clamp(blink_r, 0.0, 1.0)), 4),
                        "blink": bool(is_blink),
                        "wink": wink,
                        "confidence": 0.98,
                        "face_box": [round(x_min, 4), round(y_min, 4), round(bw, 4), round(bh, 4)],
                        "features": features,
                    }
                )
                emitted += 1

            if max_frames > 0 and emitted >= max_frames:
                break

            elapsed = time.monotonic() - t_loop
            if elapsed < interval:
                time.sleep(interval - elapsed)
    finally:
        try:
            landmarker.close()
        except Exception:
            pass
        try:
            cap.release()
        except Exception:
            pass

    return 0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="panemog-eye-sota")
    p.add_argument("--fps", type=float, default=24.0)
    p.add_argument("--camera", default="")
    p.add_argument("--models-dir", default=None)
    p.add_argument("--list-cameras", action="store_true")
    p.add_argument("--self-test", action="store_true")
    p.add_argument("--max-frames", type=int, default=0)
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.list_cameras:
        print(json.dumps(_list_cameras()))
        return 0
    models_dir = Path(args.models_dir).expanduser() if args.models_dir else _default_models_dir()
    if args.self_test:
        return _run_self_test(models_dir)
    return _run_capture_loop(args, models_dir)


if __name__ == "__main__":
    raise SystemExit(main())
