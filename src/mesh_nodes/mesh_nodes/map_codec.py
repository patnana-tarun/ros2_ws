"""Map compression for the mesh (2026-12-26). Plain Python + numpy + zlib, no ROS: used by explorer_relay_node
(rover, packs) and by the laptop receiver (tools/rover_pi/receiver_one.py, unpacks). Lossless.

Why: a raw OccupancyGrid is 1 byte per cell (30-300 KB, 22-215 Wi-Fi frames). Over the Pi Zero 2W relay a lost
frame costs a resend, and the resends crowd TF off the air. A map has only 3 values (free 0, occupied 100,
unknown -1) in long runs, so it shrinks ~20-25x.

Packed data (goes into OccupancyGrid.data instead of the cells; info.width / info.height stay the real ones):
  16-byte header  b'MZ', version 1, mode, width (u32), height (u32), CRC32 of the raw cells (u32)
  mode 1  2 bits per cell (0 free, 1 occupied, 2 unknown; 4 cells per byte), then zlib level 1
  mode 2  the raw cells, zlib level 1 (fallback when the map has any other value)
A packed map is never width*height bytes long and starts with b'MZ': is_packed() tells raw from packed, so a raw
map from an old sender passes through unchanged."""
import struct
import zlib

import numpy as np

MAGIC = b'MZ'
VERSION = 1
MODE_2BIT = 1
MODE_ZLIB = 2
HEAD = struct.Struct('<2sBBIII')
LEVEL = 1
_LUT = np.array([0, 100, -1, -1], dtype=np.int8)        # code -> cell value (3 never occurs)


def pack(raw, width, height):
    """raw: the cells as bytes (int8, row-major). -> (packed bytes, mode)."""
    a = np.frombuffer(raw, dtype=np.int8)
    if a.size != width * height:
        raise ValueError('map has %d cells, info says %dx%d' % (a.size, width, height))
    crc = zlib.crc32(raw) & 0xffffffff
    free, occ = a == 0, a == 100
    if np.count_nonzero(free | occ | (a == -1)) == a.size:
        c = np.full(a.size + (-a.size) % 4, 2, dtype=np.uint8)
        c[:a.size][occ] = 1
        c[:a.size][free] = 0
        body = (c[0::4] | (c[1::4] << 2) | (c[2::4] << 4) | (c[3::4] << 6)).tobytes()
        mode = MODE_2BIT
    else:
        body, mode = raw, MODE_ZLIB
    return HEAD.pack(MAGIC, VERSION, mode, width, height, crc) + zlib.compress(body, LEVEL), mode


def is_packed(data, width, height):
    return len(data) != width * height and len(data) >= HEAD.size and bytes(data[:2]) == MAGIC


def unpack(data, width, height):
    """Packed bytes -> raw cells (bytes). Raises ValueError if anything does not match (size, CRC)."""
    data = bytes(data)
    magic, ver, mode, w, h, crc = HEAD.unpack_from(data)
    if magic != MAGIC or ver != VERSION:
        raise ValueError('not a packed map (magic %r version %d)' % (magic, ver))
    if (w, h) != (width, height):
        raise ValueError('packed %dx%d, info %dx%d' % (w, h, width, height))
    body = zlib.decompress(data[HEAD.size:])
    n = w * h
    if mode == MODE_2BIT:
        p = np.frombuffer(body, dtype=np.uint8)
        c = np.stack([p & 3, (p >> 2) & 3, (p >> 4) & 3, (p >> 6) & 3], axis=1).ravel()[:n]
        raw = _LUT[c].tobytes()
    elif mode == MODE_ZLIB:
        raw = body
    else:
        raise ValueError('unknown mode %d' % mode)
    if len(raw) != n or (zlib.crc32(raw) & 0xffffffff) != crc:
        raise ValueError('CRC / size mismatch after unpacking (%d of %d cells)' % (len(raw), n))
    return raw
