"""NDI® video output through the NDI runtime, loaded with ctypes.

Smart Bible does not ship the NDI runtime. Install "NDI Tools" or the
"NDI Runtime" from ndi.video (free); this module finds it through the
``NDI_RUNTIME_DIR_V6/V5/V4`` environment variables the installer sets.
Without it, NDI output is simply reported as unavailable.

NDI® is a registered trademark of Vizrt NDI AB.
"""

from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path

LIB_NAMES = {
    "win32": ["Processing.NDI.Lib.x64.dll", "Processing.NDI.Lib.x86.dll"],
    "darwin": ["libndi.dylib", "libndi.4.dylib"],
}.get(sys.platform, ["libndi.so.6", "libndi.so.5", "libndi.so"])


def _fourcc(a: str, b: str, c: str, d: str) -> int:
    return ord(a) | ord(b) << 8 | ord(c) << 16 | ord(d) << 24


FOURCC_BGRA = _fourcc("B", "G", "R", "A")
FRAME_PROGRESSIVE = 1
TIMECODE_SYNTHESIZE = (1 << 63) - 1


class SendCreate(ctypes.Structure):
    _fields_ = [
        ("p_ndi_name", ctypes.c_char_p),
        ("p_groups", ctypes.c_char_p),
        ("clock_video", ctypes.c_bool),
        ("clock_audio", ctypes.c_bool),
    ]


class VideoFrameV2(ctypes.Structure):
    _fields_ = [
        ("xres", ctypes.c_int),
        ("yres", ctypes.c_int),
        ("FourCC", ctypes.c_uint32),
        ("frame_rate_N", ctypes.c_int),
        ("frame_rate_D", ctypes.c_int),
        ("picture_aspect_ratio", ctypes.c_float),
        ("frame_format_type", ctypes.c_int),
        ("timecode", ctypes.c_int64),
        ("p_data", ctypes.c_void_p),
        ("line_stride_in_bytes", ctypes.c_int),
        ("p_metadata", ctypes.c_char_p),
        ("timestamp", ctypes.c_int64),
    ]


_lib = None
_error = ""


def _candidates() -> list[Path]:
    dirs = [os.environ.get(v) for v in ("NDI_RUNTIME_DIR_V6", "NDI_RUNTIME_DIR_V5", "NDI_RUNTIME_DIR_V4")]
    if sys.platform == "win32":
        pf = os.environ.get("ProgramFiles", r"C:\Program Files")
        dirs += [rf"{pf}\NDI\NDI 6 Runtime\v6", rf"{pf}\NDI\NDI 5 Runtime\v5", rf"{pf}\NDI\NDI 6 Tools\Runtime"]
    paths = [Path(d) / n for d in dirs if d for n in LIB_NAMES]
    paths += [Path(n) for n in LIB_NAMES]  # system search path
    return paths


def load() -> bool:
    """Load and initialise the NDI runtime once. Returns availability."""
    global _lib, _error
    if _lib is not None:
        return True
    if _error:
        return False
    for path in _candidates():
        try:
            lib = ctypes.CDLL(str(path))
        except OSError:
            continue
        try:
            lib.NDIlib_initialize.restype = ctypes.c_bool
            lib.NDIlib_send_create.restype = ctypes.c_void_p
            lib.NDIlib_send_create.argtypes = [ctypes.POINTER(SendCreate)]
            lib.NDIlib_send_send_video_v2.argtypes = [ctypes.c_void_p, ctypes.POINTER(VideoFrameV2)]
            lib.NDIlib_send_destroy.argtypes = [ctypes.c_void_p]
            if not lib.NDIlib_initialize():
                _error = "This computer's CPU is not supported by NDI."
                return False
        except AttributeError:
            continue
        _lib = lib
        return True
    _error = "NDI runtime not found. Install NDI Tools or the NDI Runtime (ndi.video)."
    return False


def unavailable_reason() -> str:
    load()
    return _error


class NdiSender:
    """One named NDI source. ``send`` takes a QImage (converted to BGRA)."""

    def __init__(self, name: str):
        self.name = name
        self.handle = None
        if not load():
            raise RuntimeError(_error)
        self._name_bytes = name.encode("utf-8")
        desc = SendCreate(self._name_bytes, None, False, False)
        self.handle = _lib.NDIlib_send_create(ctypes.byref(desc))
        if not self.handle:
            raise RuntimeError("Could not create the NDI source.")
        self._keep = None

    def send(self, image) -> None:
        from PySide6.QtGui import QImage

        if not self.handle:
            return
        img = image.convertToFormat(QImage.Format_ARGB32)  # memory order B,G,R,A on little-endian
        frame = VideoFrameV2()
        frame.xres, frame.yres = img.width(), img.height()
        frame.FourCC = FOURCC_BGRA
        frame.frame_rate_N, frame.frame_rate_D = 30000, 1001
        frame.picture_aspect_ratio = img.width() / max(1, img.height())
        frame.frame_format_type = FRAME_PROGRESSIVE
        frame.timecode = TIMECODE_SYNTHESIZE
        size = img.bytesPerLine() * img.height()
        buf = (ctypes.c_ubyte * size).from_buffer_copy(memoryview(img.constBits())[:size])
        frame.p_data = ctypes.addressof(buf)
        frame.line_stride_in_bytes = img.bytesPerLine()
        self._keep = buf  # NDI reads the buffer during the (synchronous) call
        _lib.NDIlib_send_send_video_v2(self.handle, ctypes.byref(frame))

    def close(self) -> None:
        if self.handle and _lib is not None:
            _lib.NDIlib_send_destroy(self.handle)
        self.handle = None
