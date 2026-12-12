"""Native Swift HD 3D Rasterizer + Kitty Graphics Protocol (KGP) bridge for Divergence mode."""

from __future__ import annotations

import base64
import fcntl
import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import termios
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from panemog.divergence import children_of, lineage_path, live_pane_nodes
from panemog.divergence_3d import (
    DEFAULT_CAM_DIST,
    base_tree_target,
    compute_3d_tree_coords,
)
from panemog.state import state_dir

_DEFAULT_SWIFTC = "/usr/bin/swiftc"
RASTER_BINARY_NAME = "panemog-3d-raster"
RASTER_SOURCE_PATH = Path(__file__).resolve().parent / "assets" / "divergence_3d_raster.swift"
_KGP_CHUNK_SIZE = 4096


def _find_swiftc() -> str | None:
    if os.path.isfile(_DEFAULT_SWIFTC) and os.access(_DEFAULT_SWIFTC, os.X_OK):
        return _DEFAULT_SWIFTC
    return shutil.which("swiftc")


def raster_binary_path(cache_dir: Path | str | None = None) -> Path:
    """Return cached path for the compiled native 3D rasterizer binary."""
    base = Path(cache_dir).expanduser() if cache_dir is not None else state_dir()
    return base / "bin" / RASTER_BINARY_NAME


def _atomic_write_text(path: Path, text: str, prefix: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=path.parent, prefix=prefix)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp_path, path)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def ensure_3d_raster_binary(
    cache_dir: Path | str | None = None,
    *,
    force: bool = False,
    source_path: Path | str | None = None,
) -> Path | None:
    """Compile ``divergence_3d_raster.swift`` into ``cache_dir/bin/panemog-3d-raster`` if needed."""
    if sys.platform != "darwin":
        return None

    src = Path(source_path) if source_path is not None else RASTER_SOURCE_PATH
    try:
        if not src.is_file():
            return None
        src_stat = src.stat()
        source_hash = hashlib.sha256(src.read_bytes()).hexdigest()
    except OSError:
        return None

    bin_path = raster_binary_path(cache_dir)
    stamp_path = bin_path.with_suffix(".sha256")

    if not force and bin_path.is_file() and os.access(bin_path, os.X_OK):
        try:
            bin_stat = bin_path.stat()
            stamp_hash = (
                stamp_path.read_text(encoding="utf-8").strip()
                if stamp_path.is_file()
                else None
            )
            hash_ok = stamp_hash is None or stamp_hash == source_hash
            if hash_ok and bin_stat.st_mtime_ns >= src_stat.st_mtime_ns:
                return bin_path
        except OSError:
            pass

    swiftc = _find_swiftc()
    if not swiftc:
        return None

    tmp_path = ""
    try:
        bin_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(dir=bin_path.parent, prefix=".tmp-3d-raster-")
        os.close(fd)
        res = subprocess.run(
            [
                swiftc,
                "-O",
                "-framework",
                "CoreGraphics",
                "-framework",
                "CoreText",
                "-framework",
                "Foundation",
                "-lz",
                str(src),
                "-o",
                tmp_path,
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=60,
        )
        if res.returncode != 0 or not os.path.isfile(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
            return None
        os.chmod(tmp_path, 0o755)
        os.replace(tmp_path, bin_path)
        _atomic_write_text(stamp_path, f"{source_hash}\n", ".tmp-3d-stamp-")
        return bin_path
    except Exception:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        return None


def _env_truthy(env: Mapping[str, str], key: str) -> bool:
    val = env.get(key)
    return bool(str(val).strip()) if val is not None else False


def detect_3d_gfx_protocol(env: Mapping[str, str] | None = None) -> str:
    """Choose best inline 3D pixel graphics protocol (``kitty``, ``osc1337``, or ``ansi``)."""
    eff = os.environ if env is None else env
    if (
        _env_truthy(eff, "SSH_CLIENT")
        or _env_truthy(eff, "SSH_TTY")
        or _env_truthy(eff, "SSH_CONNECTION")
    ):
        return "ansi"

    term_program = str(eff.get("TERM_PROGRAM") or "").lower()
    term = str(eff.get("TERM") or "").lower()
    inside_zellij = _env_truthy(eff, "ZELLIJ") or _env_truthy(eff, "ZELLIJ_SESSION_NAME")

    if (
        _env_truthy(eff, "GHOSTTY_RESOURCES_DIR")
        or "ghostty" in term_program
        or _env_truthy(eff, "KITTY_WINDOW_ID")
        or "kitty" in term
        or "kitty" in term_program
        or _env_truthy(eff, "WEZTERM_EXECUTABLE")
        or _env_truthy(eff, "WEZTERM_PANE")
        or "wezterm" in term_program
    ):
        # Zellij 0.45+ natively parses and forwards KGP per-pane.
        return "kitty"

    if (_env_truthy(eff, "ITERM_SESSION_ID") or "iterm" in term_program) and not inside_zellij:
        return "osc1337"

    return "ansi"


def get_terminal_pixel_size(
    fd: int | None = None,
    *,
    cols: int = 100,
    rows: int = 30,
    max_w: int = 1440,
    max_h: int = 860,
) -> tuple[int, int]:
    """Query TTY pixel dimensions via TIOCGWINSZ and clamp preserving aspect ratio."""
    px_w = 0
    px_h = 0
    target_fd = fd
    if target_fd is None and sys.stdout.isatty():
        try:
            target_fd = sys.stdout.fileno()
        except Exception:
            target_fd = None

    if target_fd is not None:
        try:
            buf = fcntl.ioctl(target_fd, termios.TIOCGWINSZ, b"\x00" * 8)
            _rows, _cols, xp, yp = struct.unpack("HHHH", buf)
            if xp >= 160 and yp >= 120:
                px_w, px_h = int(xp), int(yp)
        except Exception:
            pass

    if px_w <= 0 or px_h <= 0:
        px_w = max(1, int(cols)) * 10
        px_h = max(1, int(rows)) * 20

    scale = min(1.0, max_w / float(px_w), max_h / float(px_h))
    out_w = max(480, int(round(px_w * scale)))
    out_h = max(260, int(round(px_h * scale)))
    return (out_w, out_h)


def encode_kitty_frame(
    png_bytes: bytes,
    *,
    cols: int,
    rows: int,
    image_id: int = 77,
    placement_id: int = 1,
    quiet: int = 2,
) -> str:
    """Encode PNG bytes into a chunked Kitty Graphics Protocol sequence for atomic update."""
    if not png_bytes:
        return ""
    c_val = max(1, int(cols))
    r_val = max(1, int(rows))
    i_val = max(1, int(image_id))
    p_val = max(1, int(placement_id))
    q_val = int(quiet)

    b64 = base64.b64encode(png_bytes).decode("ascii")
    chunks = [
        b64[i : i + _KGP_CHUNK_SIZE] for i in range(0, len(b64), _KGP_CHUNK_SIZE)
    ] or [""]
    total = len(chunks)
    parts: list[str] = []
    for idx, chunk in enumerate(chunks):
        more = 1 if idx < total - 1 else 0
        if idx == 0:
            header = (
                f"a=T,f=100,t=d,q={q_val},i={i_val},p={p_val},"
                f"C=1,c={c_val},r={r_val},m={more}"
            )
        else:
            header = f"m={more}"
        parts.append(f"\x1b_G{header};{chunk}\x1b\\")
    return "".join(parts)


def clear_kitty_graphics(*, quiet: int = 2) -> str:
    """Return Kitty Graphics Protocol escape sequence clearing all placed images."""
    return f"\x1b_Ga=d,d=A,q={int(quiet)}\x1b\\"


def encode_osc1337_frame(png_bytes: bytes, *, cols: int, rows: int) -> str:
    """Encode PNG bytes using iTerm2 OSC 1337 inline image escape sequence."""
    if not png_bytes:
        return ""
    b64 = base64.b64encode(png_bytes).decode("ascii")
    return (
        f"\x1b]1337;File=name=ZGl2ZXJnZS5wbmc=;size={len(png_bytes)};"
        f"inline=1;width={max(1, int(cols))};height={max(1, int(rows))};"
        f"preserveAspectRatio=0:{b64}\x07"
    )


def build_3d_scene_payload(
    run: Mapping[str, Any],
    *,
    px_w: int = 1280,
    px_h: int = 720,
    cols: int = 120,
    rows: int = 34,
    yaw: float = 0.55,
    pitch: float = 0.32,
    cam_dist: float = DEFAULT_CAM_DIST,
    pan: tuple[float, float, float] = (0.0, 0.0, 0.0),
    selected_id: str = "",
    hovered_id: str = "",
    anim_phase: float = 0.0,
    show_pruned: bool = True,
    auto_orbit: bool = False,
    filter_query: str = "",
    status_banner: str = "",
    show_inspector: bool = True,
    out_png: str = "",
    encode_protocol: str = "",
    image_id: int = 77,
    placement_id: int = 1,
    coords_cache: tuple[Mapping[str, tuple[float, float, float]], tuple[float, float, float], float] | None = None,
) -> dict[str, Any]:
    """Assemble JSON scene payload matching ``divergence_3d.py`` world geometry."""
    nodes = run.get("nodes") or {}
    if coords_cache is not None:
        coords, base_tgt, floor_y = coords_cache
    else:
        coords = compute_3d_tree_coords(run)
        if coords:
            ys = [c[1] for c in coords.values()]
            base_tgt = base_tree_target(coords)
            floor_y = max(ys) + 1.25
        else:
            base_tgt = (0.0, 0.0, 0.0)
            floor_y = 2.0

    crowned_id = str(run.get("crowned_node_id") or "")
    focus_id = hovered_id if (hovered_id and hovered_id in nodes) else selected_id
    winning_spine = set(lineage_path(nodes, crowned_id)) if crowned_id and crowned_id in nodes else set()
    selected_spine = set(lineage_path(nodes, focus_id)) if focus_id and focus_id in nodes else set()

    target = [base_tgt[0] + pan[0], base_tgt[1] + pan[1], base_tgt[2] + pan[2]]

    node_items: list[dict[str, Any]] = []
    for nid, (wx, wy, wz) in coords.items():
        node = nodes.get(nid) or {}
        st = str(node.get("status") or "active")
        if not show_pruned and st == "pruned":
            continue
        node_items.append(
            {
                "id": nid,
                "parent_id": node.get("parent_id"),
                "choice_slot": node.get("choice_slot"),
                "x": float(wx),
                "y": float(wy),
                "z": float(wz),
                "title": " ".join(str(node.get("title") or nid).split()),
                "status": st,
                "agent": str(node.get("agent") or ""),
                "turn_count": int(node.get("turn_count") or 0),
                "snippet": " ".join(str(node.get("snippet") or "").split()),
                "question": " ".join(str(node.get("question") or "").split()),
                "prune_reason": str(node.get("prune_reason") or ""),
                "tab_name": str(node.get("tab_name") or ""),
                "children": children_of(nodes, nid),
                "in_winning": nid in winning_spine,
                "in_selected": nid in selected_spine,
            }
        )

    crumb_chain = (
        lineage_path(nodes, focus_id)
        if focus_id and focus_id in nodes
        else (["root"] if "root" in nodes else [])
    )
    breadcrumbs = []
    for cid in crumb_chain:
        cnode = nodes.get(cid) or {}
        breadcrumbs.append(
            {
                "id": cid,
                "title": " ".join(str(cnode.get("title") or cid).split()),
                "crowned": cid == crowned_id,
                "focused": cid == focus_id,
                "winning": cid in winning_spine,
            }
        )

    return {
        "px_w": max(320, int(px_w)),
        "px_h": max(200, int(px_h)),
        "cols": max(48, int(cols)),
        "rows": max(14, int(rows)),
        "yaw": float(yaw),
        "pitch": float(pitch),
        "cam_dist": float(cam_dist),
        "target": target,
        "floor_y": float(floor_y),
        "selected_id": selected_id,
        "hovered_id": hovered_id,
        "crowned_id": crowned_id,
        "anim_phase": float(anim_phase),
        "show_inspector": bool(show_inspector),
        "auto_orbit": bool(auto_orbit),
        "filter_query": filter_query,
        "status_banner": status_banner,
        "live_count": len(live_pane_nodes(run)),
        "total_count": len(nodes),
        "max_branches": int(run.get("max_branches") or 128),
        "breadcrumbs": breadcrumbs,
        "nodes": node_items,
        "out_png": str(out_png or ""),
        "encode_protocol": str(encode_protocol or ""),
        "image_id": int(image_id),
        "placement_id": int(placement_id),
    }


def _parse_hit_rects(raw_rects: Any) -> dict[tuple[int, int, int, int], str]:
    rects: dict[tuple[int, int, int, int], str] = {}
    if not isinstance(raw_rects, list):
        return rects
    for item in raw_rects:
        if isinstance(item, list) and len(item) >= 5:
            try:
                rect = (int(item[0]), int(item[1]), int(item[2]), int(item[3]))
                nid = str(item[4])
                if rect[2] > 0 and rect[3] > 0 and nid:
                    rects[rect] = nid
            except (TypeError, ValueError):
                continue
    return rects


class Native3DRasterClient:
    """Persistent subprocess client to ``panemog-3d-raster`` for low-latency KGP frames."""

    def __init__(self, binary_path: Path | str | None = None) -> None:
        self._binary = Path(binary_path) if binary_path is not None else ensure_3d_raster_binary()
        self._proc: subprocess.Popen[str] | None = None

    @property
    def available(self) -> bool:
        return self._binary is not None and self._binary.is_file()

    def _spawn(self) -> bool:
        if not self.available or self._binary is None:
            return False
        self.close()
        try:
            self._proc = subprocess.Popen(
                [str(self._binary)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                bufsize=1,
            )
            return True
        except OSError:
            self._proc = None
            return False

    def _request_once(self, line_in: str) -> dict[str, Any] | None:
        if self._proc is None or self._proc.poll() is not None:
            if not self._spawn():
                return None
        assert self._proc is not None
        assert self._proc.stdin is not None
        assert self._proc.stdout is not None
        self._proc.stdin.write(line_in)
        self._proc.stdin.flush()
        resp_line = self._proc.stdout.readline()
        if not resp_line:
            return None
        parsed = json.loads(resp_line)
        return parsed if isinstance(parsed, dict) else None

    def _send_and_parse(self, payload: Mapping[str, Any]) -> dict[str, Any] | None:
        if not self.available:
            return None
        line_in = json.dumps(payload, separators=(",", ":")) + "\n"
        resp: dict[str, Any] | None = None
        for attempt in range(2):
            try:
                resp = self._request_once(line_in)
            except Exception:
                resp = None
            if resp is not None:
                break
            self.close()
            if attempt == 0:
                self._spawn()
        if not resp or not resp.get("ok"):
            return None
        return resp

    def render_frame_encoded(
        self, payload: Mapping[str, Any]
    ) -> tuple[str, dict[tuple[int, int, int, int], str]] | None:
        """Render and return pre-encoded KGP/OSC1337 escape sequence + hit_rects cleanly."""
        resp = self._send_and_parse(payload)
        if resp is None:
            return None
        seq = str(resp.get("frame_seq") or "")
        if not seq:
            return None
        return (seq, _parse_hit_rects(resp.get("hit_rects")))

    def render_frame(
        self, payload: Mapping[str, Any]
    ) -> tuple[bytes, dict[tuple[int, int, int, int], str]] | None:
        """Render a scene payload into ``(png_bytes, hit_rects)`` via the native daemon."""
        resp = self._send_and_parse(payload)
        if resp is None:
            return None
        rects = _parse_hit_rects(resp.get("hit_rects"))
        out_png = str(resp.get("out_png") or "")
        png_bytes = b""
        if resp.get("png_b64"):
            try:
                png_bytes = base64.b64decode(str(resp["png_b64"]))
            except Exception:
                return None
        elif out_png:
            try:
                png_bytes = Path(out_png).read_bytes()
            except OSError:
                return None
        if not png_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
            return None
        return (png_bytes, rects)

    def close(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        for stream in (proc.stdin, proc.stdout):
            try:
                if stream:
                    stream.close()
            except OSError:
                pass
        try:
            proc.wait(timeout=0.4)
        except Exception:
            try:
                proc.kill()
                proc.wait(timeout=0.4)
            except Exception:
                pass

    def __enter__(self) -> Native3DRasterClient:
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.close()


def render_3d_png(
    run: Mapping[str, Any],
    *,
    px_w: int = 1280,
    px_h: int = 720,
    cols: int = 120,
    rows: int = 34,
    yaw: float = 0.55,
    pitch: float = 0.32,
    cam_dist: float = DEFAULT_CAM_DIST,
    pan: tuple[float, float, float] = (0.0, 0.0, 0.0),
    selected_id: str = "",
    hovered_id: str = "",
    anim_phase: float = 0.0,
    show_pruned: bool = True,
    auto_orbit: bool = False,
    filter_query: str = "",
    status_banner: str = "",
    show_inspector: bool = True,
    out_path: str | Path | None = None,
    binary_path: Path | str | None = None,
) -> tuple[bytes, dict[tuple[int, int, int, int], str]] | None:
    """Render one HD PNG frame of ``run`` (optionally writing atomically to ``out_path``)."""
    eff_sel = selected_id
    if not eff_sel and (run.get("nodes") or {}):
        eff_sel = str(run.get("crowned_node_id") or "root")

    out_str = str(Path(out_path).expanduser()) if out_path else ""
    payload = build_3d_scene_payload(
        run,
        px_w=px_w,
        px_h=px_h,
        cols=cols,
        rows=rows,
        yaw=yaw,
        pitch=pitch,
        cam_dist=cam_dist,
        pan=pan,
        selected_id=eff_sel,
        hovered_id=hovered_id,
        anim_phase=anim_phase,
        show_pruned=show_pruned,
        auto_orbit=auto_orbit,
        filter_query=filter_query,
        status_banner=status_banner,
        show_inspector=show_inspector,
        out_png=out_str,
    )
    with Native3DRasterClient(binary_path=binary_path) as client:
        return client.render_frame(payload)
