"""Offline prototype for the IHU 3.0 CarPlay map stream. No vehicle access.

Input is ALREADY authenticated/decrypted by a future, independently validated
IHU 3.0 transport. This module never negotiates a stream or touches the DIM.
The output is Annex B for a dedicated decoder, not the central-screen decoder.
"""
from dataclasses import dataclass
from enum import Enum, auto

MAP_STREAM = 111
MAIN_STREAM = 110
PICTURE = 0
SETTINGS = 1
MAX_CONFIG = 512
MAX_PICTURE = 512 * 1024
START = b"\x00\x00\x00\x01"


class State(Enum):
    DISCONNECTED = auto()
    WAIT_CONFIG = auto()
    WAIT_IDR = auto()
    RUNNING = auto()
    FAILED = auto()


class PacketError(ValueError):
    pass


@dataclass(frozen=True)
class DecoderInput:
    is_config: bool
    annex_b: bytes


def _nal(nal: bytes, expected: int | None = None) -> int:
    if not nal or nal[0] & 0x80:
        raise PacketError("empty NAL / forbidden bit")
    kind = nal[0] & 31
    if not 1 <= kind <= 23 or (expected is not None and kind != expected):
        raise PacketError("unexpected NAL type")
    return kind


def configuration(data: bytes) -> tuple[int, bytes]:
    """Parse the SPS and PPS of an AVCDecoderConfigurationRecord."""
    if len(data) < 8 or len(data) > MAX_CONFIG or data[0] != 1:
        raise PacketError("invalid configuration size or version")
    if data[4] & 0xFC != 0xFC or data[5] & 0xE0 != 0xE0:
        raise PacketError("invalid reserved bits")
    width = (data[4] & 3) + 1
    if width == 3:
        raise PacketError("reserved NAL length width")
    pos = 6
    result = []
    for expected in (7, 8):
        if expected == 7:
            count = data[5] & 31
        else:
            if pos >= len(data):
                raise PacketError("missing PPS count")
            count = data[pos]
            pos += 1
        if not count:
            raise PacketError("missing parameter sets")
        for _ in range(count):
            if pos + 2 > len(data):
                raise PacketError("truncated parameter-set length")
            size = int.from_bytes(data[pos:pos + 2], "big")
            pos += 2
            if not size or size > len(data) - pos:
                raise PacketError("truncated parameter set")
            nal = data[pos:pos + size]
            _nal(nal, expected)
            result.append(START + nal)
            pos += size
    # Some high profiles carry optional extension fields. The old Lysview DIM
    # path consumes only SPS/PPS. Refuse extensions until a real capture is
    # available and their format can be verified independently.
    if pos != len(data):
        raise PacketError("unsupported avcC extension")
    return width, b"".join(result)


def picture(data: bytes, width: int) -> tuple[bytes, bool, bool]:
    """Validate all length-prefixed NALs before handing anything to a decoder."""
    if width not in (1, 2, 4) or not data or len(data) > MAX_PICTURE:
        raise PacketError("invalid picture size or length width")
    pos = 0
    units = []
    idr = False
    inter = False
    output_size = 0
    while pos < len(data):
        if len(data) - pos < width:
            raise PacketError("truncated NAL length")
        size = int.from_bytes(data[pos:pos + width], "big")
        pos += width
        if not size or size > len(data) - pos:
            raise PacketError("truncated/empty NAL")
        nal = data[pos:pos + size]
        kind = _nal(nal)
        idr |= kind == 5
        inter |= kind in (1, 2, 3, 4)
        output_size += 4 + size
        if output_size > MAX_PICTURE:
            raise PacketError("expanded packet exceeds decoder limit")
        units.append(START + nal)
        pos += size
    return b"".join(units), idr, inter


class MapStream:
    """Fail closed on damaged map data; no requests for keyframes on stream 110."""
    def __init__(self) -> None:
        self.state = State.DISCONNECTED
        self.session = None
        self.width = 0
        self.failure = None

    def connect(self, session: int) -> None:
        if self.session == session and self.state is not State.DISCONNECTED:
            return  # same session cannot clear a fatal failure
        self.session = session
        self.state = State.WAIT_CONFIG
        self.width = 0
        self.failure = None

    def disconnect(self, session: int) -> None:
        if session == self.session:
            self.state = State.DISCONNECTED
            self.session = None
            self.width = 0

    def lost(self, session: int, stream: int) -> None:
        if session == self.session and stream == MAP_STREAM:
            self._fail("map packet lost; require a new connection")

    def _fail(self, reason: str) -> None:
        self.state = State.FAILED
        self.width = 0
        self.failure = reason

    def feed(self, session: int, stream: int, kind: int,
             data: bytes) -> DecoderInput | None:
        if stream != MAP_STREAM or session != self.session:
            return None
        if self.state in (State.DISCONNECTED, State.FAILED):
            return None
        try:
            if kind == SETTINGS:
                self.width, config = configuration(data)
                self.state = State.WAIT_IDR
                return DecoderInput(True, config)
            if kind != PICTURE:
                return None
            if self.state is State.WAIT_CONFIG:
                return None
            annex_b, idr, inter = picture(data, self.width)
            if idr and inter:
                raise PacketError("mixed key and inter slices")
            if self.state is State.WAIT_IDR:
                if not idr:
                    return None
                self.state = State.RUNNING
            return DecoderInput(False, annex_b)
        except PacketError as exc:
            self._fail(str(exc))
            return None
