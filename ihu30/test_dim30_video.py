"""Bench-only end-to-end test of the native IHU30 stream receiver.

Generates five real H.264 frames (synthetic colour pattern, not a CarPlay
capture), repacks them into the already-decrypted stream-111 records, feeds
the C receiver, and independently decodes the resulting Annex B stream with
FFmpeg. It never uses vehicle firmware, keys, a phone, or the DIM.

Requirements: Python 3, a Linux C compiler, and FFmpeg with libx264.
Run: python3 ihu30/test_dim30_video.py
"""
import ctypes as C
from pathlib import Path
import re
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
START = b"\x00\x00\x00\x01"
CONFIG, FRAME = 1, 2
W, H, FRAMES = 640, 384, 5


def run(*args, input=None):
    return subprocess.run(args, input=input, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, check=True).stdout


def generate():
    return run("ffmpeg", "-v", "error", "-f", "lavfi", "-i",
               f"testsrc2=size={W}x{H}:rate=5", "-frames:v", str(FRAMES),
               "-c:v", "libx264", "-pix_fmt", "yuv420p", "-profile:v", "baseline",
               "-threads", "1", "-x264-params", "aud=1:repeat-headers=1:keyint=5:min-keyint=5:scenecut=0",
               "-f", "h264", "pipe:1")


def records(annex_b):
    nals = [n for n in re.split(b"\x00\x00(?:\x00)?\x01", annex_b) if n]
    sps = next(n for n in nals if n[0] & 31 == 7)
    pps = next(n for n in nals if n[0] & 31 == 8)
    cfg = (bytes([1, *sps[1:4], 255, 225]) + len(sps).to_bytes(2, "big") + sps
           + b"\x01" + len(pps).to_bytes(2, "big") + pps)
    pictures, current = [], []
    for nal in nals:
        kind = nal[0] & 31
        if kind == 9:
            if current:
                pictures.append(current)
            current = [nal]
        elif kind not in (7, 8):
            if not current:
                raise AssertionError("Expected an access-unit delimiter")
            current.append(nal)
    if current:
        pictures.append(current)
    assert len(pictures) == FRAMES, len(pictures)
    return cfg, [b"".join(len(n).to_bytes(4, "big") + n for n in group)
                 for group in pictures]


class Receiver(C.Structure):
    _fields_ = [("state", C.c_int), ("session", C.c_uint32), ("width", C.c_uint)]


def native_roundtrip(cfg, pictures, folder):
    libpath = folder / "libdim30.so"
    run("cc", "-std=c99", "-Wall", "-Wextra", "-Werror", "-pedantic", "-shared", "-fPIC",
        str(HERE / "dim30_native.c"), "-o", str(libpath))
    lib = C.CDLL(str(libpath))
    lib.dim30_init.argtypes = [C.POINTER(Receiver)]
    lib.dim30_init.restype = None
    lib.dim30_connect.argtypes = [C.POINTER(Receiver), C.c_uint32]
    lib.dim30_connect.restype = None
    lib.dim30_disconnect.argtypes = [C.POINTER(Receiver), C.c_uint32]
    lib.dim30_disconnect.restype = None
    lib.dim30_receive.argtypes = [C.POINTER(Receiver), C.c_uint32, C.c_uint,
                                  C.c_uint, C.c_void_p, C.c_size_t, C.c_void_p,
                                  C.c_size_t, C.POINTER(C.c_size_t)]
    lib.dim30_receive.restype = C.c_int
    rx = Receiver()
    lib.dim30_init(C.byref(rx))
    lib.dim30_connect(C.byref(rx), 42)
    out = C.create_string_buffer(512 * 1024)

    def feed(stream, kind, packet):
        src = C.create_string_buffer(packet)
        n = C.c_size_t()
        result = lib.dim30_receive(C.byref(rx), 42, stream, kind, src, len(packet),
                                  out, len(out), C.byref(n))
        return result, out.raw[:n.value]

    assert feed(110, 1, cfg) == (0, b"")  # center display untouched
    result, header = feed(111, 1, cfg)
    assert result == CONFIG and header.startswith(START)
    output = [header]
    for packet in pictures:
        result, frame = feed(111, 0, packet)
        assert result == FRAME
        output.append(frame)
    lib.dim30_disconnect(C.byref(rx), 42)
    assert feed(111, 0, pictures[0]) == (0, b"")
    return b"".join(output)


def decode(annex):
    return run("ffmpeg", "-v", "error", "-xerror", "-f", "h264", "-i", "pipe:0",
               "-pix_fmt", "yuv420p", "-f", "rawvideo", "pipe:1", input=annex)


def main():
    original = generate()
    cfg, pictures = records(original)
    with tempfile.TemporaryDirectory() as dest:
        recovered = native_roundtrip(cfg, pictures, Path(dest))
    expected, actual = decode(original), decode(recovered)
    assert len(expected) == FRAMES * W * H * 3 // 2, len(expected)
    assert actual == expected, "Decoded pixels differ after stream-111 framing"
    print(f"PASS: {FRAMES} real H.264 synthetic frames, {W}x{H}, decoded pixels identical.")
    print("No IHU hardware, phone handshake or DIM display was used.")


if __name__ == "__main__":
    main()
