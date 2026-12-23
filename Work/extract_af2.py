#!/usr/bin/env python3
"""extract_af2.py - build a le_parse-style flat image from the packed AF2.EXE.

The official AF2.EXE is a 32-bit DOS-extender executable (the v1.03 build
carries a tiny 16-bit MZ loader followed by a CauseWay DOS Extender MZ stub
and a linear module; v1.00 carries a plain DOS/4GW MZ stub + LE module) whose
payload (everything from image offset 0x1730 up to the end of the image data)
is scrambled by a simple in-house routine (tools/D.ASM, wrapped by tools/I.C).
The game's own startup stub embeds the same routine and checks two marker
dwords at [end-8]/[end-4], so this script can find the block by itself and
recognise an already decrypted input:

  1. find and parse the module header (objects, page map/fixup tables)
     exactly like pcrecomp's tools/le/le_parse.py and build the flat image
     with every fixup applied.  v1.03 starts with a tiny 16-bit MZ loader
     followed by a second MZ - the CauseWay DOS Extender (Doug Huffman) stub -
     whose own e_lfanew at mz_off + 0x3C names the module header: a CauseWay
     '3P' linear executable (parsed by CWay3PImage) or a classic LE/LX one.
     The header offset comes from e_lfanew when it is valid, else from a
     DOS/32A stub header (ID32 / DOS/32A marker), else from a DOS/4GW 'BW'
     header, else from nested MZ headers (mz_off + e_lfanew), else from a
     validated scan for LE/LX/'3P'.  A DOS/32A 'LC' (Linear Compressed)
     module cannot be loaded as an LE image directly and is reported
     together with the diagnostic hex dumps,
  2. locate the D.ASM decoder loop in the stub and read the block bounds
     (image addresses) from the `mov esi, start / mov ecx, end` pair in front
     of the loop; map the block through the page table to its raw file
     offset/length (this is the 0x1067D / 0x15BEF8 pair of tools/I.C),
  3. read the marker `cmp dword [end-8], imm32` / `[end-4], imm32` pair from
     the stub; if the image already holds those values the input is plain and
     the decoder is skipped, otherwise the block is decoded with the exact
     NovaLogic loop from D.ASM (32-bit arithmetic preserved),
  4. rebuild the image from the decoded file bytes and write it as one flat
     little-endian blob from 0x0EF4D to EOF (1,477,356 bytes; the layout is
     the one v1.00's af2.img has, which is 1,473,012 bytes),
   5. read CauseWay's 32-bit relocation list if one is found (the v1.03 file
     ends with the 0x00005678 marker, but that is ordinary image data / BSS
     tail, not a table) and apply it the way LEImage.build() applies the LE
     fixup tables: the extender's loader adds the load base to the dword at
     each listed image offset.  Take EIP/ESP from the image's own startup
     stub (image 0x1295, `mov esp, 0x10c0` at 0x13D5), then print objects
     and, only when --compare names a reference image, diff the whole image
     against it.

Only the standard library is used and the input file is never modified.
The default paths are derived from this script's location (the project root
is the parent of the tools directory), so it runs from any working directory.

Usage:
    python extract_af2.py [..\\Game\\AF2.EXE] [-o ..\\work_103\\af2_103.img]
                          [--file-offset 0x1067D --length 0x15BEF8] [--dump]
                          [--no-decrypt] [--base 0x400000] [--json out.json]
                          [--compare <reference flat image>]
"""

import argparse
import json
import os
import re
import struct
import sys

# Fixed keys of the NovaLogic decoder, straight from tools/D.ASM.
NL_EAX = 0x2349EB12
NL_EBX = 0x439A9EFA
NL_ADD = 0x001ABB09

# tools/I.C (v1.03): raw file offset and length of the packed block.
IC_FILE_OFFSET = 0x1067D
IC_LENGTH = 0x15BEF8

# v1.03: the flat 32-bit image (the segment CauseWay loads) starts right here;
# everything in front of it is the 16-bit MZ loader (0..0x53D) plus the CauseWay
# extender core and its tables.  Every known landmark lands where v1.00's
# af2.img has it: the "CheckSum..Copyright 'xx NovaLogic" header at image
# 0x0000, the decoder stub at image 0x14DE/0x14EF (= file 0x1042B/0x1043C,
# the v1.00 stub offsets 0x14DE/0x14EF in af2.img), the scrambled block at
# image 0x1730..0x15E720 (= file 0x1067D..0x16D66D, the tools/I.C pair).
# Cross-check: the v1.00 AF2.EXE is 1,534,273 bytes = 0x0EF4D + 0x1679F4
# (0x1679F4 = 1,473,012 = af2.img), i.e. its page data starts at the same
# 0x0EF4D and its image runs to EOF.
RAW_FLAT_OFFSET = 0x0EF4D

# End of the decoded block in image addresses (0x0EF4D + 0x15E720 = 0x16D66D in
# the file); anything after it is extender tables / post-image data.
FLAT_BLOCK_END = 0x15E720

# Start of the decoded block in image addresses (= tools/I.C's file 0x1067D
# minus RAW_FLAT_OFFSET): image 0x0000..0x1730 in front of it is the game's own
# header (CheckSum..Copyright 'xx NovaLogic) and its startup stub, unscrambled.
FLAT_BLOCK_START = IC_FILE_OFFSET - RAW_FLAT_OFFSET

# v1.03: AF2.EXE ends with the CauseWay 3P relocation trailer.  The last dword
# of the file is the size of the table sitting just in front of it (0x5678 in
# v1.03: table at file 0x1723C1, size dword at 0x177A35), so the flat image
# ends where the table starts.  The table's own bytes are not part of the
# image; the trailer size is only believed when it lands past the scrambled
# block and stays below this bound.
FLAT_TRAILER_MAX = 0x40000

# The startup stub of the flat image lives in front of the scrambled block
# (image 0x0000..0x1730) and is byte-identical in v1.00's af2.img and v1.03
# (the first 0x1408 bytes of the image match):
#   0x1295  cli / mov eax,esp / mov ebx,ss / mov [0x11d0],eax / mov [0x11cc],ebx
#   0x13D5  mov eax,ds / mov esp,0x10c0 / mov ss,eax   (the DOS stack)
# so the program's entry EIP and ESP are read from the image with these two
# patterns; the v1.00 values are only the fallback.
KNOWN_FLAT_ENTRY = 0x1295
KNOWN_FLAT_STACK = 0x10C0
FLAT_ENTRY_PATTERN = (b"\xFA\x89\xE0\x8C\xD3"           # cli; mov eax,esp; mov ebx,ss
                      b"\xA3\xD0\x11\x00\x00"           # mov [0x11d0],eax
                      b"\x89\x1D\xCC\x11\x00\x00")      # mov [0x11cc],ebx
FLAT_STACK_PATTERN = b"\x8C\xD8\xBC"                    # mov eax,ds; mov esp,imm32
FLAT_STACK_TAIL = b"\x8E\xD0"                           # mov ss,eax

# Marker dwords the stub checks at [end-8] / [end-4] (used when the stub's
# own `cmp` immediates cannot be located).  These are the v1.00 values; v1.03
# has its own pair, read from the stub's `cmp dword [addr], imm32` opcodes.
KNOWN_MARKERS = (0xA24BC68D, 0xB35CD79F)

# `cmp dword [abs32], imm32` encoding used by the stub's marker checks.
CMP_ABS_PREFIX = b"\x81\x3D"

# Byte patterns a decoded function body typically begins with.
X86_PROLOGUE = (b"\x55\x8B\xEC", b"\x55\x89\xE5", b"\x83\xEC", b"\x53\x56\x57",
                b"\x8B\xFF", b"\x60", b"\x9C", b"\xE8")

# Size of the v1.00 reference flat image (af2.img), used for the size note.
REF_IMAGE_SIZE = 1473012

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# LE fixup source types (low nibble of the source byte) and their sizes.
SRC_BYTE, SRC_SEL16, SRC_PTR1616, SRC_OFF16 = 0x00, 0x02, 0x03, 0x05
SRC_PTR1632, SRC_OFF32, SRC_REL32 = 0x06, 0x07, 0x08
SRC_SIZES = {SRC_BYTE: 1, SRC_SEL16: 2, SRC_PTR1616: 4, SRC_OFF16: 2,
             SRC_PTR1632: 6, SRC_OFF32: 4, SRC_REL32: 4}

OBJ_READ, OBJ_WRITE, OBJ_EXEC, OBJ_BIG = 0x1, 0x2, 0x4, 0x2000


class LEError(Exception):
    pass


# ---------------------------------------------------------------------------
# Locating the LE/LX header (plain e_lfanew, or behind a DOS/4GW BW stub)
# ---------------------------------------------------------------------------

LE_SIGS = (b"LE" + bytes(2), b"LX" + bytes(2))  # "LE" / "LX" + 2 NUL bytes
LC_SIG = b"LC" + bytes(2)                       # DOS/32A Linear Compressed module
DOS32A_SIGS = (b"ID32", b"DOS/32A")             # markers in a DOS/32A MZ stub


def _le_header_problem(data, off):
    """None if `off` holds a plausible LE/LX header, else a short reason."""
    n = len(data)
    if off < 0x40 or off + 0x84 > n:
        return "outside the file"
    sig = bytes(data[off:off + 4])
    if sig not in LE_SIGS:
        return "signature %r" % sig
    lx = sig[:2] == b"LX"
    u16 = lambda o: struct.unpack_from("<H", data, off + o)[0]
    u32 = lambda o: struct.unpack_from("<I", data, off + o)[0]
    cpu = u16(0x08)
    if cpu not in (1, 2, 3, 4):
        return "cpu_type %d" % cpu
    npages = u32(0x14)
    eip_obj, eip = u32(0x18), u32(0x1C)
    esp_obj, esp = u32(0x20), u32(0x24)
    page_size = u32(0x28)
    last_page = u32(0x2C)
    objtab, nobj = u32(0x40), u32(0x44)
    pagemap = u32(0x48)
    fixpage, fixrec = u32(0x68), u32(0x6C)
    data_pages = u32(0x80)
    if page_size < 0x100 or page_size > 0x100000 or page_size & (page_size - 1):
        return "page_size %#x" % page_size
    if not 0 < npages <= (n - off) // page_size + 16:
        return "npages %d" % npages
    if last_page > page_size:
        return "last_page %#x" % last_page
    if not 0 < nobj <= 0x100 or off + objtab + 24 * nobj > n:
        return "object table (%d objects at %#x)" % (nobj, objtab)
    if off + pagemap + (8 if lx else 4) * npages > n:
        return "page map outside the file"
    if off + fixpage + 4 * npages > n or off + fixrec > n:
        return "fixup tables outside the file"
    if not off <= data_pages <= n:
        return "page data offset %#x" % data_pages
    if not 1 <= eip_obj <= nobj or not 1 <= esp_obj <= nobj:
        return "entry/stack object %d/%d of %d" % (eip_obj, esp_obj, nobj)
    objs = []
    for i in range(nobj):
        vs, base, fl, pti, npe, _ = struct.unpack_from("<6I", data, off + objtab + 24 * i)
        if vs > 0x10000000:
            return "object %d vsize %#x" % (i + 1, vs)
        if npe and (pti < 1 or pti + npe - 1 > npages):
            return "object %d pages %d..%d" % (i + 1, pti, pti + npe - 1)
        objs.append(vs)
    if eip >= objs[eip_obj - 1] or esp > objs[esp_obj - 1]:
        return "entry/stack %#x/%#x outside its object" % (eip, esp)
    return None


def _mz_stub_end(data):
    """Best estimates of where the 16-bit MZ stub ends (file offsets)."""
    if len(data) < 0x40:
        return []
    e_cblp, e_cp = struct.unpack_from("<HH", data, 0x02)
    e_cparhdr = struct.unpack_from("<H", data, 0x08)[0]
    out = []
    if e_cp:
        if e_cblp:
            out.append((e_cp - 1) * 512 + e_cblp)
        out.append(e_cp * 512)
    if e_cparhdr:
        out.append(e_cparhdr * 16)
    return [v for v in out if 0x40 <= v <= len(data)]


def _bw_offsets(data, mz_ends):
    """Candidate LE offsets implied by a DOS/4GW 'BW' extender header.

    A 16-bit DOS/4GW (BW) stub keeps its 'BW' marker in the reserved words of
    the MZ header (0x1C..0x23) or right after the stub; the words/dwords that
    follow hold the offset and/or the size of the extended (LE/LX) header.
    Every plausible reading (absolute offset, or stub end + size) is tried.
    """
    n = len(data)
    spots = [0x1C, 0x1E, 0x20]
    for base in mz_ends:
        for d in (0, 0x10, 0x1E, 0x20, 0x40):
            spots.append(base + d)
    out = []
    for s in sorted(set(spots)):
        if s < 0 or s + 6 > n or bytes(data[s:s + 2]) != b"BW":
            continue
        for d in range(s + 2, min(s + 0x20, n - 4) + 1, 2):
            v = struct.unpack_from("<I", data, d)[0]
            if 0x40 <= v < n:
                out.append(v)                       # absolute header offset
            for size in (struct.unpack_from("<H", data, d)[0], v):
                if 0 < size < n - s:
                    out.append(s + size)            # skip the BW header by size
                    out.append(s + 2 + size)
    return [v for v in out if 0x40 <= v < n]


CW3P_SIG = b"3P"  # CauseWay DOS Extender (Doug Huffman) linear executable


def _3p_header_problem(data, off):
    """None if `off` holds a plausible CauseWay 3P header, else a reason."""
    n = len(data)
    if off < 0x40 or off + 0x24 > n:
        return "outside the file"
    if bytes(data[off:off + 2]) != CW3P_SIG:
        return "signature %r" % bytes(data[off:off + 2])
    u16 = lambda o: struct.unpack_from("<H", data, off + o)[0]
    u32 = lambda o: struct.unpack_from("<I", data, off + o)[0]
    tables, image, nobj, nfix = u32(0x02), u32(0x06), u32(0x0A), u32(0x0E)
    eip_obj, esp_obj = u16(0x16), u16(0x1C)
    if not 0 < nobj <= 0x100:
        return "object count %d" % nobj
    if not 0 < image <= 0x10000000:
        return "image size %#x" % image
    if nfix > 0x100000:
        return "fixup count %d" % nfix
    need = 0x24 + 8 * nobj + 4 * nfix
    if tables < need:
        return "tables size %#x < %#x" % (tables, need)
    if off + tables > n:
        return "tables end %#x past EOF" % (off + tables)
    if not 1 <= eip_obj <= nobj or not 1 <= esp_obj <= nobj:
        return "entry/stack object %d/%d of %d" % (eip_obj, esp_obj, nobj)
    bases = sorted(struct.unpack_from("<I", data, off + 0x24 + 8 * i + 4)[0]
                   for i in range(nobj))
    if len(set(bases)) != len(bases) or bases[-1] >= image:
        return "object bases %s (image size %#x)" % (
            ", ".join("%#x" % b for b in bases[:4]), image)
    return None


def _nested_mz_candidates(data, mz_ends):
    """(how, offset) bases of nested MZ headers: stub ends and b'MZ' hits.

    The v1.03 AF2.EXE starts with a small 16-bit MZ loader (reading disk$);
    the second MZ - the CauseWay DOS Extender stub - begins right at the end
    of the first stub (0x53D) and has its own e_lfanew at mz_off + 0x3C.
    """
    n = len(data)
    out = []
    for v in mz_ends:
        if 0x40 <= v <= n - 0x40:
            out.append(("MZ stub end", v))
    i = data.find(b"MZ", 0x40)
    while i >= 0:
        if i + 0x40 <= n:
            out.append(("MZ scan", i))
        i = data.find(b"MZ", i + 1)
    return out


def _dos32a_offsets(data, mz_ends):
    """Candidate module offsets named by a DOS/32A stub header.

    DOS/32A binds a real-mode stub in front of the module; the stub carries a
    'ID32' / 'DOS/32A' marker and words/dwords nearby that hold the offset of
    the LE, LX or LC module behind it (or the stub size to skip).  Every
    reading of the words around the marker becomes a candidate file offset.
    """
    n = len(data)
    limit = min(n, max([0x10000] + mz_ends) + 0x1000)
    out = []
    for sig in DOS32A_SIGS:
        i = data.find(sig, 0x40, limit)
        while i >= 0:
            lo = max(0, i - 0x10)
            hi = min(n - 4, i + len(sig) + 0x20)
            for d in range(lo, hi + 1, 2):
                v = struct.unpack_from("<I", data, d)[0]
                if 0x40 <= v < n:
                    out.append(v)                      # absolute module offset
                w = struct.unpack_from("<H", data, d)[0]
                for size in (w, v):
                    if 0 < size < n:
                        out.append(i + size)           # skip stub + size
                        out.append(i + len(sig) + size)
            i = data.find(sig, i + 1, limit)
    for base in mz_ends:                           # module right after the stub
        out.append((base + 0xF) & ~0xF)
    return sorted(set(v for v in out if 0x40 <= v < n))


def find_lc_header(data):
    """File offset of a DOS/32A 'LC' (Linear Compressed) module, or None."""
    i = data.find(LC_SIG, 0x40)
    while i >= 0:
        if i + 0x40 <= len(data):
            return i
        i = data.find(LC_SIG, i + 1)
    return None


def hexdump(data, start, end, width=16):
    """Print data[start:end] as a classic hex dump."""
    n = len(data)
    start = max(0, min(start, n))
    end = max(start, min(end, n))
    for base in range(start, end, width):
        row = bytes(data[base:base + width])
        hexs = " ".join("%02X" % b for b in row)
        text = "".join(chr(b) if 0x20 <= b < 0x7F else "." for b in row)
        print("    %06X  %-*s  %s" % (base, 3 * width - 1, hexs, text))


def dump_diagnostics(data):
    """Hex dumps that pin the layout down when no LE/LX header is recognised."""
    n = len(data)
    hits = []
    for sig in DOS32A_SIGS:
        i = data.find(sig)
        if i >= 0:
            hits.append("%s at %#x" % (sig.decode("ascii"), i))
    lc = find_lc_header(data)
    if lc is not None:
        hits.append("LC at %#x (%d bytes to EOF)" % (lc, n - lc))
    print("    DOS/32A markers: %s" % (", ".join(hits) if hits else "none"))
    mz_ends = _mz_stub_end(data)
    print("    MZ stub end candidates: %s"
          % (", ".join("%#x" % v for v in mz_ends) if mz_ends else "none"))
    nest = _nested_mz_candidates(data, mz_ends)[:8]
    for how, mz_off in nest:
        rel = struct.unpack_from("<I", data, mz_off + 0x3C)[0]
        cand = mz_off + rel
        sig = bytes(data[cand:cand + 4]) if 0 <= cand <= n - 4 else b""
        print("    nested MZ at %#x (%s): e_lfanew %#x -> file %#x %r"
              % (mz_off, how, rel, cand, sig))
        if sig[:2] in (b"LE", b"LX", CW3P_SIG):
            print("    --- hex dump: candidate header at %#x ---" % cand)
            hexdump(data, cand, cand + 0x40)
    for label, a, b in (("first 128 bytes", 0, 0x80),
                        ("0x530..0x650", 0x530, 0x650),
                        ("0x10400..0x10600 (decoder stub)", 0x10400, 0x10600),
                        ("%#x..%#x (image start)" % (RAW_FLAT_OFFSET, RAW_FLAT_OFFSET + 0x90),
                         RAW_FLAT_OFFSET, RAW_FLAT_OFFSET + 0x90),
                        ("%#x..%#x (tables before the image)" % (RAW_FLAT_OFFSET - 0x100, RAW_FLAT_OFFSET),
                         RAW_FLAT_OFFSET - 0x100, RAW_FLAT_OFFSET)):
        print("    --- hex dump: %s ---" % label)
        hexdump(data, a, b)
    if lc is not None:
        print("    --- hex dump: LC header at %#x ---" % lc)
        hexdump(data, lc, lc + 0x40)
    dump_decoder_search(data)


def find_image_header(data):
    """Return (offset, format, note) of the executable module's header.

    AF2.EXE (v1.03) starts with a small 16-bit MZ loader (reading disk$); the
    second MZ - the CauseWay DOS Extender (Doug Huffman) stub - begins at the
    end of the first stub (0x53D) and its own e_lfanew at mz_off + 0x3C names
    the module header: a CauseWay '3P' header or a classic LE/LX header.
    Tried in order: the outer e_lfanew, DOS/32A markers, DOS/4GW 'BW', every
    nested MZ (stub-end candidates and b'MZ' hits) through mz_off + e_lfanew
    (then the absolute e_lfanew), then a validated scan for 'LE'/'LX'/'3P'.
    """
    n = len(data)
    if n < 0x40:
        raise LEError("file too small for an MZ header")
    tried = []

    def probe(off, note):
        if not 0x40 <= off < n:
            return None
        if _le_header_problem(data, off) is None:
            sig = bytes(data[off:off + 2])
            return off, ("LX" if sig == b"LX" else "LE"), note
        if bytes(data[off:off + 2]) == CW3P_SIG:
            why3 = _3p_header_problem(data, off)
            if why3 is None:
                return off, "3P", note
            tried.append("3P at %#x: %s" % (off, why3))
        return None

    e_lfanew = struct.unpack_from("<I", data, 0x3C)[0]
    r = probe(e_lfanew, "e_lfanew")
    if r:
        return r
    why = _le_header_problem(data, e_lfanew)
    if 0x40 <= e_lfanew <= n - 4 and bytes(data[e_lfanew:e_lfanew + 4]) == LC_SIG:
        why = "DOS/32A Linear Compressed (LC) module header"
    mz_ends = _mz_stub_end(data)
    for off in _dos32a_offsets(data, mz_ends):
        r = probe(off, "DOS/32A ID32/DOS/32A stub header")
        if r:
            return r
    for off in _bw_offsets(data, mz_ends):
        r = probe(off, "DOS/4GW BW extender header")
        if r:
            return r
    for how, mz_off in _nested_mz_candidates(data, mz_ends):
        rel = struct.unpack_from("<I", data, mz_off + 0x3C)[0]
        for cand, tag in ((mz_off + rel, "nested MZ %#x (%s) + e_lfanew %#x" % (mz_off, how, rel)),
                          (rel, "nested MZ %#x (%s), absolute e_lfanew %#x" % (mz_off, how, rel))):
            r = probe(cand, tag)
            if r:
                return r
    # headers just in front of the image start (CauseWay tables / 3P / LE)
    for off in range(0x10400, 0x10600, 0x10):
        r = probe(off, "pre-image header probe at %#x" % off)
        if r:
            return r
    valid = []
    for sig, fmt in ((LE_SIGS[0], "LE"), (LE_SIGS[1], "LX"), (CW3P_SIG, "3P")):
        i = data.find(sig, 0x40)
        while i >= 0:
            if fmt == "3P":
                ok = i % 16 == 0 and _3p_header_problem(data, i) is None
            else:
                ok = _le_header_problem(data, i) is None
            if ok:
                valid.append((i, fmt))
            i = data.find(sig, i + 1)
    if valid:
        valid.sort(key=lambda t: (0 if t[0] % 512 == 0 else (1 if t[0] % 16 == 0 else 2), t[0]))
        off, fmt = valid[0]
        aligned = 512 if off % 512 == 0 else (16 if off % 16 == 0 else 1)
        return off, fmt, "%d-byte aligned %s signature scan" % (aligned, fmt)
    alt = ""
    if mz_ends:
        alt = "; MZ stub end candidates: %s" % ", ".join("%#x" % v for v in mz_ends)
    if tried:
        alt += "; " + "; ".join(tried[:4])
    lc = find_lc_header(data)
    if lc is not None:
        raise LEError("no LE/LX/3P header found (e_lfanew %#x: %s%s); a DOS/32A Linear "
                      "Compressed (LC) module header is at file %#x (%d bytes to EOF). "
                      "LC is DOS/32A's compressed module container and must be "
                      "unpacked by DOS/32A before an LE/LX header becomes readable."
                      % (e_lfanew, why, alt, lc, n - lc))
    raise LEError("no LE/LX/3P header found (e_lfanew %#x: %s%s)" % (e_lfanew, why, alt))


class LEImage:
    """LE/LX reader and flat-image builder (rules of tools/le/le_parse.py)."""

    def __init__(self, data, hdr=None, fmt=None, note=None):
        self.data = data
        if bytes(data[:2]) != b"MZ":
            raise LEError("not an MZ executable")
        if hdr is None:
            hdr, fmt, note = find_image_header(data)
        if fmt == "3P":
            raise LEError("3P (CauseWay) module is handled by CWay3PImage")
        self.hdr, self.hdr_note, self.fmt = hdr, note, fmt
        sig = bytes(data[self.hdr:self.hdr + 2])
        self.lx = sig == b"LX"

        def u32(off):
            return struct.unpack_from("<I", data, self.hdr + off)[0]

        self.npages = u32(0x14)
        self.eip_obj, self.eip = u32(0x18), u32(0x1C)
        self.esp_obj, self.esp = u32(0x20), u32(0x24)
        self.page_size = u32(0x28)
        self.last_page = u32(0x2C)   # LE: size of last page; LX: page offset shift
        self.objtab, self.nobj = u32(0x40), u32(0x44)
        self.pagemap = u32(0x48)
        self.fixpage, self.fixrec = u32(0x68), u32(0x6C)
        self.nimports = u32(0x74)
        self.data_pages = u32(0x80)  # file offset of the page data (from file start)
        if not self.page_size or self.npages == 0 or self.nobj == 0:
            raise LEError("implausible LE header (pages=%d, page_size=%#x, objects=%d)"
                          % (self.npages, self.page_size, self.nobj))
        self.objects = []
        for i in range(self.nobj):
            vs, base, fl, pti, npe, _ = struct.unpack_from(
                "<6I", data, self.hdr + self.objtab + 24 * i)
            self.objects.append(dict(index=i + 1, vsize=vs, base=base, flags=fl,
                                     page_index=pti, npages=npe))

    def page_file_offset(self, page):
        """Return (file offset, byte count) of logical page `page` (1-based)."""
        pm = self.hdr + self.pagemap
        if self.lx:
            off, size, flags = struct.unpack_from("<IHH", self.data, pm + 8 * (page - 1))
            if flags not in (0, 3):
                raise LEError("LX page %d has unsupported flags %#x" % (page, flags))
            return self.data_pages + (off << self.last_page), size
        e = self.data[pm + 4 * (page - 1):pm + 4 * page]
        num = (e[0] << 16) | (e[1] << 8) | e[2]
        if num == 0:
            raise LEError("LE page %d is not stored in the file" % page)
        size = self.last_page if page == self.npages else self.page_size
        return self.data_pages + (num - 1) * self.page_size, size

    def object_bytes(self, obj):
        """Raw object contents as laid out by the page table (vsize bytes)."""
        buf = bytearray(obj["vsize"])
        for k in range(obj["npages"]):
            off, size = self.page_file_offset(obj["page_index"] + k)
            chunk = self.data[off:off + size]
            dst = k * self.page_size
            n = max(0, min(len(chunk), len(buf) - dst))
            buf[dst:dst + n] = chunk[:n]
        return buf

    def fixups(self):
        """Yield (page, src_flags, src_offsets, (kind, target_obj, toff, add))."""
        d, base = self.data, self.hdr + self.fixrec
        for page in range(1, self.npages + 1):
            lo, hi = struct.unpack_from("<II", d, self.hdr + self.fixpage + 4 * (page - 1))
            p, end = base + lo, base + hi
            while p < end:
                src, flags = d[p], d[p + 1]
                p += 2
                if src & 0x20:
                    count = d[p]
                    p += 1
                else:
                    count = 1
                    srcoffs = [struct.unpack_from("<h", d, p)[0]]
                    p += 2
                kind = flags & 3
                if kind != 0:
                    raise LEError("page %d: import/entry fixups (type %d) are not supported"
                                  % (page, kind))
                if flags & 0x40:
                    tobj = struct.unpack_from("<H", d, p)[0]
                    p += 2
                else:
                    tobj = d[p]
                    p += 1
                stype = src & 0x0F
                toff = 0
                if stype != SRC_SEL16:
                    if flags & 0x10:
                        toff = struct.unpack_from("<I", d, p)[0]
                        p += 4
                    else:
                        toff = struct.unpack_from("<H", d, p)[0]
                        p += 2
                add = 0
                if flags & 0x04:
                    if flags & 0x20:
                        add = struct.unpack_from("<I", d, p)[0]
                        p += 4
                    else:
                        add = struct.unpack_from("<H", d, p)[0]
                        p += 2
                if src & 0x20:
                    srcoffs = list(struct.unpack_from("<%dh" % count, d, p))
                    p += 2 * count
                yield page, src, srcoffs, ("internal", tobj, toff, add)

    def build(self, base=None):
        """Return (flat image, image base, objects with `addr`, applied fixups)."""
        lo0 = min(o["base"] for o in self.objects)
        delta = 0 if base is None else base - lo0
        objs = [dict(o, addr=o["base"] + delta) for o in self.objects]
        lo = min(o["addr"] for o in objs)
        hi = max(o["addr"] + o["vsize"] for o in objs)
        img = bytearray(hi - lo)
        for o in objs:
            b = self.object_bytes(o)
            img[o["addr"] - lo:o["addr"] - lo + len(b)] = b
        page_obj = {}
        for o in objs:
            for k in range(o["npages"]):
                page_obj[o["page_index"] + k] = (o, k * self.page_size)
        relocs, seen = [], set()
        for page, src, srcoffs, (_, tobj, toff, add) in self.fixups():
            if page not in page_obj:
                continue
            o, pbase = page_obj[page]
            stype = src & 0x0F
            if tobj == 0:                      # LE: object 0 means the object itself
                target = o["addr"] + toff + add
            elif 1 <= tobj <= len(objs):
                target = objs[tobj - 1]["addr"] + toff + add
            else:
                raise LEError("fixup on page %d targets object %d (only %d objects)"
                              % (page, tobj, len(objs)))
            for so in srcoffs:
                off = pbase + so
                if off < 0 or off + SRC_SIZES.get(stype, 4) > o["vsize"]:
                    continue
                at = o["addr"] + off
                if (at, stype) in seen:
                    continue
                seen.add((at, stype))
                i = at - lo
                if stype in (SRC_OFF32, SRC_PTR1632):
                    struct.pack_into("<I", img, i, target & 0xFFFFFFFF)
                elif stype == SRC_REL32:
                    struct.pack_into("<I", img, i, (target - (at + 4)) & 0xFFFFFFFF)
                elif stype == SRC_OFF16:
                    struct.pack_into("<H", img, i, target & 0xFFFF)
                elif stype in (SRC_BYTE, SRC_SEL16, SRC_PTR1616):
                    pass
                else:
                    raise LEError("unknown fixup source type %#x at %#x" % (stype, at))
                relocs.append(dict(at=at, type=stype, target=target))
        relocs.sort(key=lambda r: r["at"])
        return img, lo, objs, relocs

    def entry(self, objs):
        return objs[self.eip_obj - 1]["addr"] + self.eip

    def stack(self, objs):
        return objs[self.esp_obj - 1]["addr"] + self.esp


# ---------------------------------------------------------------------------
# CauseWay DOS Extender (Doug Huffman) '3P' linear executable
# ---------------------------------------------------------------------------

class CWay3PImage:
    """Reader and flat-image builder for a CauseWay 3P module.

    Header (packed offsets from the '3P' signature):
      0x00  '3P'
      0x02  u32 size_of_header_and_tables
      0x06  u32 total_image_size
      0x0A  u32 obj_count
      0x0E  u32 fixup_count
      0x12  u32 eip_offset
      0x16  u16 eip_obj
      0x18  u32 esp_offset
      0x1C  u16 esp_obj
      0x20  u32 flags
      0x24  obj_count entries of 8 bytes: u32 vsize_and_flags, u32 base_offset
      then  fixup_count dwords (relocations), then the image data.

    The vsize_and_flags packing is undocumented; the split that fits the object
    bases and total_image_size is chosen (normally size in the low 24 bits,
    flags in the high byte) and reported.
    """

    SIZE_SPLITS = (
        ("low24/hi8", lambda v: (v & 0x00FFFFFF, v >> 24)),
        ("low28/hi4", lambda v: (v & 0x0FFFFFFF, v >> 28)),
        ("hi24/lo8", lambda v: (v >> 8, v & 0xFF)),
        ("full32", lambda v: (v, 0)),
    )

    def __init__(self, data, hdr, note=""):
        self.data = data
        n = len(data)
        self.hdr = hdr
        self.hdr_note = note
        self.fmt = "3P"
        self.lx = False
        if hdr + 0x24 > n or bytes(data[hdr:hdr + 2]) != CW3P_SIG:
            raise LEError("no 3P header at file %#x" % hdr)
        u16 = lambda o: struct.unpack_from("<H", data, hdr + o)[0]
        u32 = lambda o: struct.unpack_from("<I", data, hdr + o)[0]
        self.tables_size = u32(0x02)
        self.image_size = u32(0x06)
        self.nobj = u32(0x0A)
        self.nfixups = u32(0x0E)
        self.eip = u32(0x12)
        self.eip_obj = u16(0x16)
        self.esp = u32(0x18)
        self.esp_obj = u16(0x1C)
        self.flags = u32(0x20)
        need = 0x24 + 8 * self.nobj + 4 * self.nfixups
        if (not 0 < self.nobj <= 0x100 or not 0 < self.image_size <= 0x10000000
                or self.nfixups > 0x100000 or self.tables_size < need
                or hdr + self.tables_size > n):
            print("[!] 3P header at file %#x has non-standard fields:" % hdr)
            hexdump(data, hdr, hdr + 0x40)
            raise LEError("implausible 3P header at %#x (tables %#x, need %#x, "
                          "image %#x, objects %d, fixups %d)"
                          % (hdr, self.tables_size, need, self.image_size,
                             self.nobj, self.nfixups))
        if not 1 <= self.eip_obj <= self.nobj or not 1 <= self.esp_obj <= self.nobj:
            print("[!] 3P header at file %#x has odd entry/stack fields:" % hdr)
            hexdump(data, hdr, hdr + 0x40)
            raise LEError("3P entry/stack object %d/%d of %d objects"
                          % (self.eip_obj, self.esp_obj, self.nobj))
        entries = [struct.unpack_from("<II", data, hdr + 0x24 + 8 * i)
                   for i in range(self.nobj)]
        self.objects, self.size_split = self._make_objects(entries, hdr)
        self.fixups_raw = [struct.unpack_from("<I", data,
                                              hdr + 0x24 + 8 * self.nobj + 4 * i)[0]
                           for i in range(self.nfixups)]
        self.data_base = hdr + self.tables_size
        self.layout = self._assign_file_data()
        self.npages = 0
        self.page_size = 0
        self.last_page = 0
        self.data_pages = self.data_base

    def _make_objects(self, entries, hdr):
        image = self.image_size
        order = sorted(range(len(entries)), key=lambda i: entries[i][1])
        best = None
        for name, fn in self.SIZE_SPLITS:
            objs, bad = [], 0
            for raw, base in entries:
                vs, fl = fn(raw)
                if base + vs > image:
                    bad += 1
                objs.append((vs, fl))
            for k in range(len(order) - 1):
                i, j = order[k], order[k + 1]
                if entries[i][1] + objs[i][0] > entries[j][1]:
                    bad += 1
            if best is None or bad < best[0]:
                best = (bad, name, objs)
            if bad == 0:
                break
        bad, name, sizes = best
        if bad:
            print("[!] 3P object table at file %#x does not fit image size %#x "
                  "(split %s):" % (hdr, image, name))
            hexdump(self.data, hdr, hdr + 0x40)
            raise LEError("cannot decode 3P object sizes (best split %s, %d conflicts)"
                          % (name, bad))
        objs = []
        for i, (raw, base) in enumerate(entries):
            vs, fl = sizes[i]
            objs.append(dict(index=i + 1, vsize=vs, base=base, flags=fl,
                             flags_text=("%X" % fl) if fl else "",
                             page_index=0, npages=0))
        return objs, name

    def _assign_file_data(self):
        """Give every object (file_off, file_len); linear image layout preferred."""
        n = len(self.data)
        base0 = self.data_base
        if base0 + self.image_size <= n:
            for o in self.objects:
                off = base0 + o["base"]
                o["file_off"] = off
                o["file_len"] = max(0, min(o["vsize"], n - off))
            return "linear"
        cur = base0
        for o in self.objects:
            o["file_off"] = cur
            o["file_len"] = max(0, min(o["vsize"], max(0, n - cur)))
            cur += o["vsize"]
        if cur > n:
            print("[note] 3P packed image data ends at %#x, past EOF %#x; clipped"
                  % (cur, n))
        return "packed"

    def build(self, base=None):
        """Return (flat image, image base, objects with `addr`, fixup records)."""
        lo0 = min(o["base"] for o in self.objects)
        delta = 0 if base is None else base - lo0
        objs = [dict(o, addr=o["base"] + delta) for o in self.objects]
        lo = min(o["addr"] for o in objs)
        hi = max(o["addr"] + o["vsize"] for o in objs)
        img = bytearray(hi - lo)
        for o in objs:
            chunk = bytes(self.data[o["file_off"]:o["file_off"] + o["file_len"]])
            dst = o["addr"] - lo
            img[dst:dst + len(chunk)] = chunk
        relocs = []
        for f in self.fixups_raw:
            at = lo + f if f < self.image_size else lo
            relocs.append(dict(at=at, type="3P", target=f))
        relocs.sort(key=lambda r: r["at"])
        return img, lo, objs, relocs

    def entry(self, objs):
        return objs[self.eip_obj - 1]["addr"] + self.eip

    def stack(self, objs):
        return objs[self.esp_obj - 1]["addr"] + self.esp


def load_module(data):
    """Open the executable in `data` as LE/LX (LEImage) or CauseWay 3P."""
    if bytes(data[:2]) != b"MZ":
        raise LEError("not an MZ executable")
    off, fmt, note = find_image_header(data)
    if fmt == "3P":
        return CWay3PImage(data, off, note)
    return LEImage(data, off, fmt, note)


def _ascending_runs(data, lo, hi, image_size):
    """Runs of strictly ascending dwords in data[lo:hi], each one a valid
    offset into an `image_size`-byte image (the shape of a CauseWay 3P
    relocation list: 3P stores the image offsets of the dwords the loader has
    to add the load base to, sorted ascending).  Tried at every 4-byte phase
    so an unaligned list is still found.  Returns [(file_offset, count)]."""
    runs = []
    for phase in range(4):
        pruns = []
        p = lo + phase
        while p + 4 <= hi:
            v = struct.unpack_from("<I", data, p)[0]
            if not 0 < v < image_size:
                p += 4
                continue
            q, prv = p + 4, v
            while q + 4 <= hi:
                w = struct.unpack_from("<I", data, q)[0]
                if not prv < w < image_size:
                    break
                prv, q = w, q + 4
            cnt = (q - p) // 4
            # A list the binder did not sort shows up as touching runs: glue
            # them back into one candidate (the validation scores them all).
            if pruns and pruns[-1][0] + 4 * pruns[-1][1] == p:
                pruns[-1] = (pruns[-1][0], pruns[-1][1] + cnt)
            else:
                pruns.append((p, cnt))
            p = q
        runs.extend(pruns)
    return runs


class FlatImage:
    """Direct view of a flat 32-bit image embedded in the packed file.

    v1.03: the first MZ loader ends at 0x53D, the CauseWay DOS Extender core
    and its tables follow up to 0x0EF4D, and the game image itself - a flat
    32-bit segment starting with "CheckSum..Copyright 'xx NovaLogic" like the
    v1.00 af2.img - begins at 0x0EF4D and runs to EOF (1 477 356 bytes, the
    same size as v1.00's af2.img).  Inside it every v1.00 landmark is at the
    v1.00 image address: the decoder stub at 0x14DE/0x14EF is file
    0x1042B/0x1043C, the
    scrambled block at 0x1730..0x15E720 is file 0x1067D..0x16D66D, and
    0x0EF4D + 0x1679F4 is the v1.00 AF2.EXE size.

    `build(base)` returns the raw file bytes `data[off:EOF]` as the image; the
    image base is 0 unless the caller (main) rebases it.  The CauseWay
    relocation list found by find_relocations() is applied the way the
    extender's loader does it: every listed dword gets the load base added
    (which is the identity for base 0, the linked layout).

    The bytes after the scrambled block are ordinary image data / BSS tail:
    the file ends with the 0x00005678 marker, but that dword is not the size
    of a CauseWay relocation table - there is no trailer to carve off, so
    `image_len` runs to EOF (as v1.00's af2.img did).
    """

    def __init__(self, data, off=RAW_FLAT_OFFSET, note="flat 32-bit image"):
        self.data = data
        self.off = off
        self.hdr = off
        self.hdr_note = note
        self.fmt = "FLAT"
        self.lx = False
        self.nobj = 1
        self.npages = 0
        self.page_size = 0
        self.last_page = 0
        self.data_pages = off
        n = len(data)
        # v1.03: what sits after the scrambled block (through the closing
        # 0x00005678 marker at EOF) is ordinary image data / BSS tail, not a
        # relocation table - the image runs from `off` to EOF.  No trailer is
        # carved off (matching v1.00's af2.img, which also ran to EOF).
        self.trailer = 0
        self.trailer_off = None
        self.tail_end = n
        self.image_len = n - off
        self.relocs = []          # image offsets of the 32-bit relocation dwords
        self.reloc_table = None   # (file offset, entry count) once located
        self.eip = None           # image offset of the startup stub's first insn
        self.esp = None           # initial stack pointer from the startup stub
        if self.image_len <= 0:
            raise LEError("flat image offset %#x is past EOF (%#x bytes)"
                          % (off, len(data)))
        self.objects = [dict(index=1, vsize=self.image_len, base=0, flags=0,
                             flags_text="FLAT", page_index=0, npages=0,
                             file_off=off, file_len=self.image_len)]

    def _startup(self):
        """(eip, esp) read from the startup stub in front of the block.

        The image opens with the game's own startup code: at image 0x1295 the
        entry stub (cli / mov eax,esp / mov ebx,ss / mov [0x11d0],eax /
        mov [0x11cc],ebx) and at 0x13D5 the DOS stack it switches to
        (mov eax,ds / mov esp,0x10c0 / mov ss,eax).  Both patterns are searched
        in image 0x0000..0x1730, the unscrambled header + stub area; the v1.00
        values (0x1295 / 0x10c0, the entry of AF2/work/seeds.json and the
        `mov esp, 0x10c0` of AF2/work/src/recomp_0000.c) are the fallback.
        """
        if self.eip is not None:
            return self.eip, self.esp
        self.eip, self.esp = KNOWN_FLAT_ENTRY, KNOWN_FLAT_STACK
        span = min(self.image_len, FLAT_BLOCK_START)
        img = bytes(self.data[self.off:self.off + span])
        pos = img.find(FLAT_ENTRY_PATTERN)
        if pos >= 0:
            self.eip = pos
        pos = img.find(FLAT_STACK_PATTERN)
        while 0 <= pos <= len(img) - 9:
            if img[pos + 7:pos + 9] == FLAT_STACK_TAIL:
                v = struct.unpack_from("<I", img, pos + 3)[0]
                if 0x400 <= v <= 0x100000:
                    self.esp = v
                    break
            pos = img.find(FLAT_STACK_PATTERN, pos + 1)
        return self.eip, self.esp

    def find_relocations(self, report=3):
        """Locate CauseWay's 32-bit relocation list and remember it.

        A CauseWay 3P module has no LE fixup tables: the extender's loader
        walks one flat list of 32-bit image offsets and adds the load base to
        the dword stored at each one - the flat-image counterpart of what
        LEImage.build() does from the LE fixup records.

        v1.03 stores the list in the trailer at the end of AF2.EXE (see
        parse_trailer: the last dword of the file is the size of the table in
        front of it), which is tried first.  A file without that trailer falls
        back to scanning for the list as a run of strictly ascending dwords in
        the extender's tables (in front of the image, or after the scrambled
        block), every one a valid offset into the image.  The check that tells
        a real list from the extender's other tables: the dword at that image
        offset is itself an address inside the image (a relocated pointer).
        """
        img = bytes(self.data[self.off:self.off + self.image_len])
        n = len(img)
        self.relocs, self.reloc_table = [], None
        if n < 0x100:
            return self.relocs
        if self.parse_trailer(report=report > 0):
            return self.relocs
        regions = (("in front of the image", 0x40, self.off),
                   ("after the scrambled block", self.off + FLAT_BLOCK_END,
                    self.tail_end))
        scored = []
        for where, rlo, rhi in regions:
            rlo, rhi = max(0, rlo), min(len(self.data), rhi)
            if rhi - rlo < 0x20:
                continue
            for at, cnt in _ascending_runs(self.data, rlo, rhi, n):
                if cnt < 8:
                    continue
                good = 0
                for k in range(cnt):
                    o = struct.unpack_from("<I", self.data, at + 4 * k)[0]
                    if o + 4 <= n and 0 < struct.unpack_from("<I", img, o)[0] < n:
                        good += 1
                score = good / cnt
                if score >= 0.75:
                    scored.append((score, cnt, at, where))
        if not scored:
            print("[note] no CauseWay relocation list found in front of the image "
                  "(0x40..%#x) or after the block (%#x..%#x) and no trailer"
                  % (self.off, self.off + FLAT_BLOCK_END, self.tail_end))
            return self.relocs
        scored.sort(key=lambda t: (-t[0], -t[1], t[2]))
        top = scored[0]
        for score, cnt, at, where in scored[:report]:
            first = struct.unpack_from("<%dI" % min(cnt, 8), self.data, at)
            print("[*] relocation list candidate at file %#x (%s): %d entries, "
                  "%d%% of the dwords hold an image address%s"
                  % (at, where, cnt, round(100 * score),
                     "   <== used" if (score, cnt, at, where) == top else ""))
            print("    first entries: %s" % " ".join("%#x" % e for e in first))
        _, cnt, at, _ = top
        self.reloc_table = (at, cnt)
        self.relocs = list(struct.unpack_from("<%dI" % cnt, self.data, at))
        return self.relocs

    @staticmethod
    def _reloc_score(img, offs):
        """(offsets whose dword holds an image address, ascending pairs).

        The same check find_relocations() applies to a scanned list: a real
        relocation offset points at a dword that holds a 32-bit near pointer
        into the image (0 < value < image size), and the offsets themselves
        run in ascending order.
        """
        n = len(img)
        good = asc = 0
        prv = -1
        for o in offs:
            if o + 4 <= n and 0 < struct.unpack_from("<I", img, o)[0] < n:
                good += 1
            if prv >= 0 and o > prv:
                asc += 1
            prv = o
        return good, asc

    def parse_trailer(self, report=True):
        """Parse the CauseWay 3P relocation table at the end of the file.

        The last dword of AF2.EXE is the size of the table sitting in front of
        it (0x5678 at file 0x177A35, so the table is file 0x1723C1..0x177A35);
        those bytes are not image data and image_len already stops where the
        table starts.  The body is a list of 32-bit image offsets - the dwords
        the extender's loader adds the load base to.  CauseWay's binder writes
        it either as `count` followed by that many offsets or as the bare
        dwords, so every reading of the body is scored with _reloc_score():
        count + dwords, count + dwords + terminator, bare dwords (with or
        without a 4-byte header) and the same lists read as delta-coded
        offsets.  A reading is accepted when at least 75% of its offsets point
        at a dword holding an image address.  Returns True when a list was
        accepted and stored in self.relocs / self.reloc_table.
        """
        if self.trailer_off is None:
            return False
        ts, te = self.trailer_off, len(self.data) - 4
        body = bytes(self.data[ts:te])
        L = len(body)
        if report:
            print("[*] CauseWay trailer: %#x bytes at file %#x..%#x, size dword "
                  "%#x at %#x (image ends at %#x, %#x bytes after the block)"
                  % (self.trailer, ts, te,
                     struct.unpack_from("<I", self.data, te)[0], te,
                     self.off + self.image_len,
                     max(0, ts - (self.off + FLAT_BLOCK_END))))
        if L < 16:
            return False
        img = bytes(self.data[self.off:self.off + self.image_len])
        head = struct.unpack_from("<I", body, 0)[0]
        cands = []                       # (name, skip in the body, count, delta?)
        if head and head * 4 == L - 4:
            cands.append(("count + dwords", 4, head, False))
            cands.append(("count + delta dwords", 4, head, True))
        if head and head * 4 == L - 8:
            cands.append(("count + dwords + terminator", 4, head, False))
        for skip in (0, 4):
            if L - skip >= 16 and (L - skip) % 4 == 0:
                cnt = (L - skip) // 4
                cands.append(("dwords at +%#x" % skip, skip, cnt, False))
                cands.append(("delta dwords at +%#x" % skip, skip, cnt, True))
        best = None
        for name, skip, cnt, delta in cands:
            offs = list(struct.unpack_from("<%dI" % cnt, body, skip))
            if delta:
                acc = 0
                for i, d in enumerate(offs):
                    acc = (acc + d) & 0xFFFFFFFF
                    offs[i] = acc
            good, asc = self._reloc_score(img, offs)
            score = good / cnt
            if report:
                print("    %-30s %5d entries  %3d%% point at an image address  "
                      "%3d%% ascending" % (name, cnt, round(100 * score),
                                           round(100 * asc / max(1, cnt - 1))))
            if score < 0.75:
                continue
            key = (score, asc, cnt)
            if best is None or key > best[0]:
                best = (key, name, skip, cnt, offs)
        if best is None:
            print("[note] no relocation list could be read out of the trailer; "
                  "check the hex dump of %#x..%#x" % (ts, min(ts + 0x80, te)))
            return False
        _, name, skip, cnt, offs = best
        self.relocs = offs
        self.reloc_table = (ts + skip, cnt)
        if report:
            print("[*] CauseWay relocations: %s, %d entries, list at file %#x"
                  % (name, cnt, ts + skip))
            print("    first entries: %s" % " ".join("%#x" % e for e in offs[:8]))
        return True

    def build(self, base=None):
        lo = 0 if base is None else base
        img = bytearray(self.data[self.off:self.off + self.image_len])
        relocs = []
        # CauseWay's loader rule for every listed 32-bit location: add the
        # load base to the stored (image-relative) address.
        for at in self.relocs:
            if at + 4 > len(img):
                continue
            v = struct.unpack_from("<I", img, at)[0]
            struct.pack_into("<I", img, at, (v + lo) & 0xFFFFFFFF)
            relocs.append(dict(at=at + lo, type="CW32",
                               target=(v + lo) & 0xFFFFFFFF))
        relocs.sort(key=lambda r: r["at"])
        objs = [dict(o, addr=lo) for o in self.objects]
        return img, lo, objs, relocs

    def entry(self, objs):
        # The entry stub is in the image's own header area: image 0x1295 in
        # v1.00 and v1.03 (AF2/work/seeds.json starts at 0x1295; AF2's
        # recompiled startup is RECOMP_ENTER(0x00001295u)).
        return objs[0]["addr"] + self._startup()[0]

    def stack(self, objs):
        # The startup's `mov esp, 0x10c0` (image 0x13D5).
        return objs[0]["addr"] + self._startup()[1]


# ---------------------------------------------------------------------------
# NovaLogic decoder (tools/D.ASM, decode_loop)
# ---------------------------------------------------------------------------

def nlx_decode(buf, off, length):
    """Decode `length` bytes of `buf` starting at `off`, in place.

    Exact 32-bit transcription of the D.ASM loop:
        rol  eax, 9 / mov edx,eax / sar edx,31 / and edx,001ABB09h / add eax,edx
        ror  ebp, 1 / mov ebx,[esi] / xor ebx,eax / xchg bl,bh / xor ebp,ebx
        mov  [esi], ebx / mov ebx,[esi+4] / xor ebx,ebp / ror ebx,16
        xor  eax, ebx / mov [esi+4],ebx / add esi,8 / dec ecx / jnz
    with eax=0x2349EB12, ebx=ebp=0x439A9EFA and ecx=length/8.
    """
    if length & 7:
        raise ValueError("decoder length %#x is not a multiple of 8" % length)
    mask = 0xFFFFFFFF
    eax = NL_EAX
    ebp = NL_EBX
    p = off
    end = off + length
    while p < end:
        # rol eax, 9
        eax = ((eax << 9) | (eax >> 23)) & mask
        # mov edx,eax / sar edx,31 / and edx,001ABB09h / add eax,edx
        if eax & 0x80000000:
            eax = (eax + NL_ADD) & mask
        # ror ebp, 1
        ebp = ((ebp >> 1) | ((ebp & 1) << 31)) & mask
        x, y = struct.unpack_from("<II", buf, p)
        # mov ebx,[esi] / xor ebx,eax / xchg bl,bh / xor ebp,ebx / mov [esi],ebx
        ebx = (x ^ eax) & mask
        ebx = (ebx & 0xFFFF0000) | ((ebx & 0x00FF) << 8) | ((ebx >> 8) & 0x00FF)
        ebp ^= ebx
        struct.pack_into("<I", buf, p, ebx)
        # mov ebx,[esi+4] / xor ebx,ebp / ror ebx,16 / xor eax,ebx / mov [esi+4],ebx
        ebx = (y ^ ebp) & mask
        ebx = ((ebx >> 16) | (ebx << 16)) & mask
        eax ^= ebx
        struct.pack_into("<I", buf, p + 4, ebx)
        p += 8


# ---------------------------------------------------------------------------
# Stub inspection: locate the decoder, its block bounds and its markers
# ---------------------------------------------------------------------------

# Post-fixup bytes of the D.ASM loop, from `rol eax,9` through `add esi,8`.
# The two wildcards are the encodings of `xchg bl,bh` (86 FB / 86 DF).
LOOP_RE = re.compile(
    rb"\xC1\xC0\x09"              # rol eax, 9
    rb"\x8B\xD0"                  # mov edx, eax
    rb"\xC1\xFA\x1F"              # sar edx, 1Fh
    rb"\x81\xE2\x09\xBB\x1A\x00"  # and edx, 001ABB09h
    rb"\x03\xC2"                  # add eax, edx
    rb"\xD1\xCD"                  # ror ebp, 1
    rb"\x8B\x1E"                  # mov ebx, [esi]
    rb"\x33\xD8"                  # xor ebx, eax
    rb".."                        # xchg bl, bh
    rb"\x33\xEB"                  # xor ebp, ebx
    rb"\x89\x1E"                  # mov [esi], ebx
    rb"\x8B\x5E\x04"              # mov ebx, [esi+4]
    rb"\x33\xDD"                  # xor ebx, ebp
    rb"\xC1\xCB\x10"              # ror ebx, 10h
    rb"\x33\xC3"                  # xor eax, ebx
    rb"\x89\x5E\x04"              # mov [esi+4], ebx
    rb"\x83\xC6\x08",             # add esi, 8
    re.S)

DASM_TAIL = b"\x2B\xCE\xC1\xE9\x03\x8B\xEB"   # sub ecx,esi / shr ecx,3 / mov ebp,ebx


def find_wrapper(img, loop_at):
    """Find `mov esi,<start>; mov ecx,<end>` in front of the loop.

    Returns (wrapper_off, start, end, tail_ok) or None.  The stock file has the
    full 17-byte D.ASM prologue (wrapper at loop-17); the already-decrypted
    reference image has its tail overwritten by `jmp short` + padding, leaving
    only the 10-byte BE/B9 pair at loop-17.
    """
    cands = []
    for back in range(10, 65):
        w = loop_at - back
        if w < 0:
            break
        if img[w] != 0xBE or img[w + 5] != 0xB9:
            continue
        start = struct.unpack_from("<I", img, w + 1)[0]
        end = struct.unpack_from("<I", img, w + 6)[0]
        if not (0 < start < end) or (end - start) % 8:
            continue
        tail_ok = back == 17 and bytes(img[w + 10:loop_at]) == DASM_TAIL
        prio = 0 if tail_ok else (1 if back == 17 else 2)
        cands.append((prio, -back, w, start, end, tail_ok))
    if not cands:
        return None
    cands.sort()
    _, _, w, start, end, tail_ok = cands[0]
    return w, start, end, tail_ok


def find_decoder(img, lo):
    """All plausible decoder stubs in the image: list of dicts."""
    found = []
    for m in LOOP_RE.finditer(bytes(img)):
        w = find_wrapper(img, m.start())
        if w is None:
            continue
        wpos, start, end, tail_ok = w
        if start < lo or end > lo + len(img):
            continue
        found.append(dict(loop_addr=m.start() + lo, wrapper_addr=wpos + lo,
                          start=start, end=end, tail_ok=tail_ok))
    return found


def find_decoder_raw(data):
    """Scan the whole raw file for the D.ASM loop (stub may live outside img).

    Unlike find_decoder() this ignores the image mapping: loop_addr and
    wrapper_addr are file offsets and `in_file` is set.  start/end are the
    absolute image addresses the stub loads into esi/ecx.
    """
    found = []
    raw = bytes(data)
    for m in LOOP_RE.finditer(raw):
        w = find_wrapper(raw, m.start())
        if w is None:
            continue
        wpos, start, end, tail_ok = w
        if start <= 0 or end <= start or (end - start) % 8:
            continue
        found.append(dict(loop_addr=m.start(), wrapper_addr=wpos,
                          start=start, end=end, tail_ok=tail_ok,
                          in_file=True))
    return found


def find_constant_hits(data, value, limit=8):
    """All occurrences (up to `limit`) of a little-endian dword in the file."""
    pat = struct.pack("<I", value)
    raw = bytes(data)
    hits = []
    i = raw.find(pat)
    while i >= 0:
        if len(hits) >= limit:
            return hits, True
        hits.append(i)
        i = raw.find(pat, i + 1)
    return hits, False


def decoded_prefix_ok(data, foff, n=0x80):
    """Decode a short prefix at `foff`; True/False if it looks like x86 code."""
    m = (min(n, len(data) - foff) // 8) * 8
    if m < 8:
        return None, b""
    buf = bytearray(data[foff:foff + m])
    nlx_decode(buf, 0, m)
    ok = any(bytes(buf).startswith(p) for p in X86_PROLOGUE)
    return ok, bytes(buf)


def _marker_pairs(raw):
    """All `cmp dword [addr], imm32` immediates paired as [end-8]/[end-4]."""
    seen = {}
    i = raw.find(CMP_ABS_PREFIX)
    while i >= 0:
        if i + 10 <= len(raw):
            addr, imm = struct.unpack_from("<II", raw, i + 2)
            seen.setdefault(addr, imm)
        i = raw.find(CMP_ABS_PREFIX, i + 1)
    out = [(addr + 8, imm, seen[addr + 4])
           for addr, imm in seen.items() if addr + 4 in seen]
    out.sort()
    return out


def recover_flat_length(raw, foff):
    """Decode from `foff` to EOF and list every 8-byte boundary whose last two
    dwords equal one of the stub's `cmp [end-8]/[end-4]` immediate pairs.

    The decoder is stream-ordered (state depends only on position), so one
    pass gives the state at every possible end.  Returns (hits, decoded_buf);
    each hit is dict(length, end_markers, end_addrs).
    """
    want = {}
    for end_addr, m1, m2 in _marker_pairs(raw):
        want.setdefault((m1, m2), []).append(end_addr)
    if not want:
        return [], None
    buf = bytearray(raw[foff:])
    n = len(buf) - (len(buf) % 8)
    nlx_decode(buf, 0, n)
    hits = []
    for p in range(8, n + 1, 8):
        pair = struct.unpack_from("<II", buf, p - 8)
        if pair in want:
            hits.append(dict(length=p, end_markers=pair,
                             end_addrs=want[pair]))
    return hits, buf


def dump_decoder_search(data):
    """Search the raw file for the D.ASM loop/constants and dump the tail."""
    n = len(data)
    raw = bytes(data)
    ok, head = decoded_prefix_ok(data, IC_FILE_OFFSET)
    if ok is None:
        print("    decoded prefix at %#x: (file too short)" % IC_FILE_OFFSET)
    else:
        print("    decoded prefix at %#x (%s x86 prologue): %s"
              % (IC_FILE_OFFSET, "looks like" if ok else "no", head[:24].hex()))
    loops = [m.start() for m in LOOP_RE.finditer(raw)]
    print("    D.ASM loop hits in file: %s"
          % (", ".join("%#x" % v for v in loops[:16]) if loops else "none"))
    for i in loops[:4]:
        print("    --- hex dump: loop at %#x (-0x40..+0x40) ---" % i)
        w = find_wrapper(raw, i)
        if w is not None:
            print("        wrapper at %#x: mov esi,%#x / mov ecx,%#x (%s)"
                  % (w[0], w[1], w[2],
                     "full D.ASM prologue" if w[3] else "prologue patched"))
        hexdump(data, i - 0x40, i + 0x40)
    for name, val in (("and edx, imm", NL_ADD), ("eax key", NL_EAX),
                      ("ebx/ebp key", NL_EBX)):
        hits, more = find_constant_hits(data, val)
        print("    constant %s %08X: %s%s"
              % (name, val, ", ".join("%#x" % h for h in hits) if hits else "none",
                 " ..." if more else ""))
        for h in hits[:3]:
            print("    --- hex dump: %08X at %#x (-0x40..+0x40) ---" % (val, h))
            hexdump(data, h - 0x40, h + 0x40)
    pairs = _marker_pairs(raw)
    print("    stub marker cmp pairs (end addr -> markers): %s"
          % (", ".join("%#x -> %08X %08X" % e for e in pairs[:8])
             if pairs else "none"))
    print("    --- hex dump: tail of file EOF-0x1000..EOF ---")
    hexdump(data, max(0, n - 0x1000), n)


def find_marker_checks(img, end_addr):
    """Read the stub's expected marker dwords from `cmp dword [end-8/4], imm32`."""
    out = []
    for delta in (8, 4):
        pat = b"\x81\x3D" + struct.pack("<I", end_addr - delta)
        i = bytes(img).find(pat)
        if i < 0:
            return None
        out.append(struct.unpack_from("<I", img, i + 6)[0])
    return tuple(out)


# ---------------------------------------------------------------------------
# Image address -> raw file offset (through the LE page table)
# ---------------------------------------------------------------------------

def addr_to_file(le, objs, addr):
    """Return (file offset, bytes left in this chunk, object end address)."""
    if le.fmt in ("3P", "FLAT"):
        for o in objs:
            if o["addr"] <= addr < o["addr"] + o["vsize"]:
                local = addr - o["addr"]
                if local >= o["file_len"]:
                    raise LEError("address %#x lies in the BSS part of object %d"
                                  % (addr, o["index"]))
                return (o["file_off"] + local, o["file_len"] - local,
                        o["addr"] + o["vsize"])
        raise LEError("address %#x is not inside any object" % addr)
    for o in objs:
        if o["addr"] <= addr < o["addr"] + o["vsize"]:
            local = addr - o["addr"]
            k = local // le.page_size
            if k >= o["npages"]:
                raise LEError("address %#x lies in the BSS part of object %d"
                              % (addr, o["index"]))
            off, size = le.page_file_offset(o["page_index"] + k)
            r = local % le.page_size
            if r >= size:
                raise LEError("address %#x lies past the stored part of page %d"
                              % (addr, o["page_index"] + k))
            return off + r, size - r, o["addr"] + o["vsize"]
    raise LEError("address %#x is not inside any object" % addr)


def region_file_chunks(le, objs, start, end):
    """Map image block [start, end) to its raw file offset (must be contiguous)."""
    chunks = []
    a = start
    while a < end:
        pos, avail, obj_end = addr_to_file(le, objs, a)
        n = min(avail, obj_end - a, end - a)
        chunks.append((pos, n))
        a += n
    for i in range(1, len(chunks)):
        if chunks[i][0] != chunks[i - 1][0] + chunks[i - 1][1]:
            raise LEError("block maps to non-contiguous file regions: %#x+%#x then %#x"
                          % (chunks[i - 1][0], chunks[i - 1][1], chunks[i][0]))
    if not chunks:
        raise LEError("empty block")
    return chunks[0][0], sum(n for _, n in chunks)


# ---------------------------------------------------------------------------
# Reporting helpers
# ---------------------------------------------------------------------------

def describe(o):
    if "flags_text" in o:
        fl = o["flags_text"]
    else:
        fl = "".join(c for c, b in (("R", OBJ_READ), ("W", OBJ_WRITE),
                                    ("X", OBJ_EXEC), ("32", OBJ_BIG))
                     if o["flags"] & b)
    last = o["page_index"] + o["npages"] - 1 if o["npages"] else o["page_index"]
    return ("obj %d  %#010x..%#010x  %-4s  pages %d..%d (%d)"
            % (o["index"], o["addr"], o["addr"] + o["vsize"], fl or "-",
               o["page_index"], last, o["npages"]))


def compare_images(path, img):
    try:
        with open(path, "rb") as fh:
            ref = fh.read()
    except OSError as ex:
        print("[!] cannot read compare image %s: %s" % (path, ex))
        return
    if ref == bytes(img):
        print("[*] %s: IDENTICAL to the reference image" % path)
        return
    n = min(len(ref), len(img))
    ndiff, first = 0, []
    for i in range(n):
        if ref[i] != img[i]:
            ndiff += 1
            if len(first) < 8:
                first.append(i)
    print("[*] %s: differs from the reference (sizes %d vs %d, %d differing bytes in the common range)"
          % (path, len(img), len(ref), ndiff))
    for i in first:
        print("    offset %#x: ref %02x  new %02x" % (i, ref[i], img[i]))


# Hex dump windows for the v1.03 flat layout: the CauseWay tables in front of
# the image (the window tools/I.C's 0x10600 guess cut into) and the bytes after
# the scrambled block.
FLAT_PRE_DUMP = 0x0EE80
FLAT_TAIL_HEAD = 0x180
FLAT_TAIL_FOOT = 0x100


def dump_flat_layout(data, le):
    """Hex dumps around the v1.03 flat image: extender tables and file tail.

    In v1.03 the CauseWay extender core and its tables end exactly where the
    game image begins, so the table area in front of the image is in the
    window just before RAW_FLAT_OFFSET; the 32-bit relocation list is the
    trailer at the very end of the file (the last dword is its size, so the
    table is the `trailer` bytes in front of that dword, and the image stops
    where the table starts).  All these windows lie outside the scrambled
    block, so they read the same before and after the decode.
    """
    n, off = len(data), le.off
    tail = off + FLAT_BLOCK_END
    print("[*] flat layout: %#x bytes in front of the image, image %#x..%#x "
          "(%#x bytes), scrambled block ends at file %#x, %#x bytes to EOF"
          % (off, off, n, n - off, tail, max(0, n - tail)))
    a = min(FLAT_PRE_DUMP, off)
    print("    --- hex dump: CauseWay tables in front of the image %#x..%#x ---"
          % (a, off))
    hexdump(data, a, off)
    if le.trailer:
        ts = le.trailer_off
        print("    CauseWay relocation trailer: %#x bytes at file %#x..%#x "
              "(size dword %#x at %#x); the image ends at %#x, %#x bytes of "
              "data lie between the block and the trailer"
              % (le.trailer, ts, n - 4,
                 struct.unpack_from("<I", data, n - 4)[0], n - 4,
                 off + le.image_len, max(0, ts - tail)))
        print("    --- hex dump: first 0x80 bytes of the trailer %#x..%#x ---"
              % (ts, min(ts + 0x80, n)))
        hexdump(data, ts, min(ts + 0x80, n))
    else:
        print("    [note] no CauseWay relocation trailer: last dword is %#x"
              % struct.unpack_from("<I", data, n - 4)[0])
    if tail < n:
        print("    --- hex dump: after the scrambled block %#x..%#x ---"
              % (tail, min(tail + FLAT_TAIL_HEAD, n)))
        hexdump(data, tail, min(tail + FLAT_TAIL_HEAD, n))
        if n - tail > FLAT_TAIL_HEAD + FLAT_TAIL_FOOT:
            print("    --- hex dump: end of the file %#x..%#x ---"
                  % (n - FLAT_TAIL_FOOT, n))
            hexdump(data, n - FLAT_TAIL_FOOT, n)


def compare_relocations(path, le, img):
    """Compare the CauseWay relocation dwords with the reference image.

    If v1.03 was linked at the same base as v1.00, the dword at every
    relocatable offset equals the one in af2.img (which le_parse produced with
    the v1.00 LE fixups applied); a constant delta over all entries would mean
    the image was linked at another base.
    """
    try:
        with open(path, "rb") as fh:
            ref = fh.read()
    except OSError as ex:
        print("[!] cannot read compare image %s: %s" % (path, ex))
        return
    if not le.relocs:
        print("[note] no CauseWay relocations to compare with %s" % path)
        return
    if le.reloc_table:
        print("[*] CauseWay relocation list at file %#x, %d entries"
              % le.reloc_table)
    m = min(len(img), len(ref))
    print("[*] relocation dwords vs %s (%d vs %d bytes):"
          % (path, len(img), len(ref)))
    shown = 0
    for k, at in enumerate(le.relocs):
        if shown >= 12:
            break
        if at + 4 > m:
            print("    #%-3d at %#08x  (past the end of one of the images)"
                  % (k, at))
            continue
        nv = struct.unpack_from("<I", img, at)[0]
        rv = struct.unpack_from("<I", ref, at)[0]
        print("    #%-3d at %#08x  new %08x  ref %08x  delta %s"
              % (k, at, nv, rv,
                 "0" if nv == rv else "%+#x" % ((rv - nv) & 0xFFFFFFFF)))
        shown += 1
    eq, deltas = 0, {}
    for at in le.relocs:
        if at + 4 > m:
            continue
        nv = struct.unpack_from("<I", img, at)[0]
        rv = struct.unpack_from("<I", ref, at)[0]
        if nv == rv:
            eq += 1
        else:
            d = (rv - nv) & 0xFFFFFFFF
            deltas[d] = deltas.get(d, 0) + 1
    print("    %d of %d relocation dwords equal the reference"
          % (eq, len(le.relocs)))
    for d, c in sorted(deltas.items(), key=lambda kv: -kv[1])[:6]:
        print("    %d differ by %+#x (ref - new)" % (c, d))


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Decrypt the packed AF2.EXE (v1.03) and write the flat le_parse-style image.")
    ap.add_argument("exe", nargs="?", default=os.path.join(ROOT, "Game", "AF2.EXE"),
                    help="packed AF2.EXE to read (default: %(default)s)")
    ap.add_argument("-o", "--out", default=os.path.join(ROOT, "work_103", "af2_103.img"),
                    help="flat image to write (default: %(default)s)")
    ap.add_argument("--base", type=lambda s: int(s, 0), default=None,
                    help="relocate the lowest object to this base (default: keep linker bases)")
    ap.add_argument("--file-offset", type=lambda s: int(s, 0), default=None,
                    help="raw file offset of the packed block (skips stub detection)")
    ap.add_argument("--length", type=lambda s: int(s, 0), default=None,
                    help="packed block length in bytes (skips stub detection)")
    ap.add_argument("--no-decrypt", action="store_true",
                    help="input is already decrypted; do not run the decoder")
    ap.add_argument("--json", default=None, help="also write objects/entry/stack/fixups here")
    ap.add_argument("--compare", default="",
                    help="reference flat image (for example a v1.00 af2.img) to "
                         "diff against; comparison is skipped unless this is given")
    ap.add_argument("--dump", action="store_true",
                    help="print diagnostic hex dumps (first 128 bytes, 0x530..0x650, "
                         "0x10400..0x10600, the image start, the tables in front of "
                         "it and the first 128 bytes of the CauseWay relocation "
                         "trailer), the decoder loop/constant search over the whole "
                         "file and the tail EOF-0x1000..EOF")
    a = ap.parse_args(argv)

    if not os.path.isfile(a.exe):
        print("[!] cannot open %s" % a.exe)
        return 1
    with open(a.exe, "rb") as fh:
        data = bytearray(fh.read())
    pristine = bytes(data)
    le = None
    try:
        le = load_module(data)
    except LEError as ex:
        if len(data) > RAW_FLAT_OFFSET + 0x100:
            print("[note] no LE/LX/3P header (%s)" % ex)
            print("[note] falling back to the flat 32-bit image at file %#x"
                  % RAW_FLAT_OFFSET)
            try:
                le = FlatImage(data)
            except LEError as ex2:
                print("[!] %s" % ex2)
                le = None
        if le is None:
            print("[!] %s" % ex)
            dump_diagnostics(data)
            return 1
    try:
        img, lo, objs, relocs = le.build(a.base)
    except LEError as ex:
        print("[!] %s" % ex)
        dump_diagnostics(data)
        return 1

    if a.dump:
        dump_diagnostics(data)

    print("[*] %s: %d bytes" % (a.exe, len(data)))
    if le.fmt == "FLAT":
        print("[*] flat image at file %#x (via %s): %d bytes%s"
              % (le.hdr, le.hdr_note, le.image_len,
                 ", then a %#x-byte CauseWay trailer at %#x"
                 % (le.trailer, le.trailer_off) if le.trailer else ""))
        dump_flat_layout(data, le)
    elif le.fmt == "3P":
        print("[*] 3P header at file %#x (via %s): %d objects, %d fixups, "
              "image size %#x, tables %#x, data at %#x (layout %s, vsize split %s)"
              % (le.hdr, le.hdr_note, le.nobj, le.nfixups, le.image_size,
                 le.tables_size, le.data_base, le.layout, le.size_split))
    else:
        print("[*] %s header at file %#x (via %s): %d objects, %d pages of %#x "
              "(last page %#x), page data at %#x"
              % (le.fmt, le.hdr, le.hdr_note, le.nobj, le.npages,
                 le.page_size, le.last_page, le.data_pages))
    for o in objs:
        print("    " + describe(o))
    print("    entry %#x  stack %#x  fixups %d  image base %#x"
          % (le.entry(objs), le.stack(objs), len(relocs), lo))

    marker_end = None
    marker_expect = None
    decoded = False
    rebase = 0

    if a.no_decrypt:
        print("[*] --no-decrypt: leaving the image untouched")
    elif a.file_offset is not None or a.length is not None:
        if a.file_offset is None or a.length is None:
            print("[!] --file-offset and --length must be given together")
            return 2
        foff, length = a.file_offset, a.length
        if foff < 0 or length < 0 or foff + length > len(data):
            print("[!] file range %#x + %#x is outside the file (%#x bytes)"
                  % (foff, length, len(data)))
            return 2
        try:
            nlx_decode(data, foff, length)
        except ValueError as ex:
            print("[!] %s" % ex)
            return 2
        print("[*] decoded %#x bytes at file offset %#x (command-line range)" % (length, foff))
        decoded = True
    else:
        cands = find_decoder(img, lo)
        if le.fmt == "FLAT":
            want = IC_FILE_OFFSET - RAW_FLAT_OFFSET
            for c in find_decoder_raw(data):
                length = c["end"] - c["start"]
                if c["start"] <= 0 or want + length > len(img):
                    continue
                c["markers"] = find_marker_checks(data, c["end"])
                cands.append(c)
        if not cands and le.fmt == "FLAT":
            print("[note] no decoder stub found in the file - using the "
                  "tools/I.C block: file %#x, length %#x"
                  % (IC_FILE_OFFSET, IC_LENGTH))
            cands = [dict(loop_addr=None, wrapper_addr=None, tail_ok=False,
                          start=IC_FILE_OFFSET - RAW_FLAT_OFFSET,
                          end=IC_FILE_OFFSET - RAW_FLAT_OFFSET + IC_LENGTH,
                          markers=KNOWN_MARKERS)]
        if not cands:
            print("[!] no NovaLogic decoder stub found in the image.")
            print("    Force the block with:  --file-offset %#x --length %#x"
                  % (IC_FILE_OFFSET, IC_LENGTH))
            dump_decoder_search(data)
            return 2
        for c in cands:
            if c.get("markers") is None:
                c["markers"] = find_marker_checks(data if c.get("in_file") else img,
                                                  c["end"])
        cands.sort(key=lambda c: (c["markers"] is None, not c["tail_ok"]))
        chosen = cands[0]
        for c in cands:
            if c.get("loop_addr") is None:
                where = "tools/I.C default block"
            elif c.get("in_file"):
                where = ("stub at file %#x (wrapper %#x, %s)" % (
                    c["loop_addr"], c["wrapper_addr"],
                    "full D.ASM prologue" if c["tail_ok"] else "prologue patched"))
            else:
                where = ("stub %#x (wrapper %#x, %s)" % (
                    c["loop_addr"], c["wrapper_addr"],
                    "full D.ASM prologue" if c["tail_ok"] else "prologue patched"))
            print("[*] decoder block (%s): %s, block %#x..%#x (%#x bytes)"
                  % ("chosen" if c is chosen else "other", where,
                     c["start"], c["end"], c["end"] - c["start"]))
        start, end = chosen["start"], chosen["end"]
        length = end - start
        if le.fmt == "FLAT" and a.base is None:
            want = IC_FILE_OFFSET - RAW_FLAT_OFFSET
            if start > want and want + length <= len(img):
                rebase = start - want
                img, lo, objs, relocs = le.build(rebase)
                print("[note] flat image rebased to %#x so block %#x..%#x maps "
                      "onto file %#x" % (lo, start, end, IC_FILE_OFFSET))
        marker_end, marker_expect = end, chosen["markers"]
        try:
            foff, flen = region_file_chunks(le, objs, start, end)
        except LEError as ex:
            print("[!] cannot map block %#x..%#x to the file: %s" % (start, end, ex))
            print("    Force it with:  --file-offset %#x --length %#x"
                  % (IC_FILE_OFFSET, IC_LENGTH))
            return 2
        if flen != length:
            print("[!] mapped file length %#x != block length %#x" % (flen, length))
            return 2
        same = (foff == IC_FILE_OFFSET and length == IC_LENGTH)
        print("    -> raw file offset %#x, length %#x%s"
              % (foff, length, "  [same as tools/I.C]" if same else ""))
        cur = struct.unpack_from("<II", img, end - lo - 8)
        print("    marker dwords at [%#x]: %08X %08X" % (end - 8, cur[0], cur[1]))
        if marker_expect is not None:
            print("    stub expects:                 %08X %08X" % marker_expect)
        if marker_expect is not None and cur == marker_expect:
            print("[*] markers already match - input is already decrypted, skipping decoder")
        else:
            try:
                nlx_decode(data, foff, length)
            except ValueError as ex:
                print("[!] %s" % ex)
                return 2
            print("[*] decoded %#x bytes at file offset %#x with the D.ASM routine" % (length, foff))
            decoded = True

    if decoded:
        try:
            if le.fmt == "FLAT":
                le = FlatImage(data)
            else:
                le = load_module(data)
            img, lo, objs, relocs = le.build(rebase if rebase else a.base)
        except LEError as ex:
            print("[!] rebuild after decode failed: %s" % ex)
            return 3

    if marker_end is not None:
        got = struct.unpack_from("<II", img, marker_end - lo - 8)
        if marker_expect is not None:
            if got == marker_expect:
                print("[*] markers verified at [%#x]: %08X %08X"
                      % (marker_end - 8, got[0], got[1]))
            elif decoded and le.fmt == "FLAT":
                print("[!] markers at [%#x] are %08X %08X, expected %08X %08X"
                      % (marker_end - 8, got[0], got[1], marker_expect[0], marker_expect[1]))
                try:
                    hits, _buf = recover_flat_length(pristine, foff)
                except ValueError:
                    hits = []
                hits = [h for h in hits if foff + h["length"] <= len(pristine)]
                print("[note] marker-pair boundary scan from %#x: %s"
                      % (foff, ", ".join("len %#x -> %08X %08X"
                                         % (h["length"], h["end_markers"][0],
                                            h["end_markers"][1]) for h in hits[:8])
                         if hits else "no candidates"))
                if len(hits) == 1:
                    new_len = hits[0]["length"]
                    data2 = bytearray(pristine)
                    nlx_decode(data2, foff, new_len)
                    data[:] = data2
                    le = FlatImage(data)
                    img, lo, objs, relocs = le.build(rebase if rebase else a.base)
                    length = new_len
                    marker_end = start + new_len
                    marker_expect = hits[0]["end_markers"]
                    got = struct.unpack_from("<II", img, marker_end - lo - 8)
                    if got == marker_expect:
                        print("[*] recovered block: file %#x + %#x (end %#x), "
                              "markers %08X %08X verified"
                              % (foff, new_len, foff + new_len, got[0], got[1]))
                    else:
                        print("[!] recovered length %#x did not verify (%08X %08X)"
                              % (new_len, got[0], got[1]))
                        return 3
                else:
                    dump_decoder_search(pristine)
                    print("    Decode did not reach the state the stub expects; image NOT written.")
                    print("    Check that this is the v1.03 AF2.EXE, or override --file-offset/--length.")
                    return 3
            elif decoded:
                print("[!] markers at [%#x] are %08X %08X, expected %08X %08X"
                      % (marker_end - 8, got[0], got[1], marker_expect[0], marker_expect[1]))
                print("    Decode did not reach the state the stub expects; image NOT written.")
                print("    Check that this is the v1.03 AF2.EXE, or override --file-offset/--length.")
                return 3
            else:
                print("[!] markers at [%#x] are %08X %08X, stub expects %08X %08X"
                      % (marker_end - 8, got[0], got[1], marker_expect[0], marker_expect[1]))
        else:
            ok = got == KNOWN_MARKERS
            print("[*] markers at [%#x]: %08X %08X (%s the known AF2 marker pair)"
                  % (marker_end - 8, got[0], got[1], "equal to" if ok else "differ from"))
            if decoded and le.fmt == "FLAT" and not ok:
                try:
                    hits, _buf = recover_flat_length(pristine, foff)
                except ValueError:
                    hits = []
                hits = [h for h in hits if foff + h["length"] <= len(pristine)]
                print("[note] marker-pair boundary scan from %#x: %s"
                      % (foff, ", ".join("len %#x -> %08X %08X"
                                         % (h["length"], h["end_markers"][0],
                                            h["end_markers"][1]) for h in hits[:8])
                         if hits else "no candidates"))
                if len(hits) == 1:
                    new_len = hits[0]["length"]
                    data2 = bytearray(pristine)
                    nlx_decode(data2, foff, new_len)
                    data[:] = data2
                    le = FlatImage(data)
                    img, lo, objs, relocs = le.build(rebase if rebase else a.base)
                    length = new_len
                    marker_end = start + new_len
                    got = struct.unpack_from("<II", img, marker_end - lo - 8)
                    print("[*] recovered block: file %#x + %#x (end %#x), markers "
                          "%08X %08X"
                          % (foff, new_len, foff + new_len, got[0], got[1]))
                else:
                    dump_decoder_search(pristine)

    if le.fmt == "FLAT":
        le.find_relocations()
        if le.relocs:
            # Rebuild with the CauseWay relocation list applied (the loader's
            # rule: add the load base to the dword at each listed offset).
            img, lo, objs, relocs = le.build(rebase if rebase else a.base)
            print("[*] CauseWay 32-bit relocations: %d entries applied, + base %#x"
                  % (len(relocs), lo))

    out_dir = os.path.dirname(os.path.abspath(a.out))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    with open(a.out, "wb") as fh:
        fh.write(img)
    print("[*] wrote %s" % a.out)
    print("    image size %d bytes, base %#x, EIP %#x, ESP %#x, %d fixups"
          % (len(img), lo, le.entry(objs), le.stack(objs), len(relocs)))
    if len(img) == REF_IMAGE_SIZE:
        print("    size matches the reference af2.img (%d bytes)" % REF_IMAGE_SIZE)
    elif le.fmt == "FLAT":
        print("    [note] the v1.00 reference af2.img is %d bytes; this v1.03 "
              "image is %d (%d-byte file - %#x flat start, written to EOF)"
              % (REF_IMAGE_SIZE, len(img), len(data), le.off))
    else:
        print("    [note] size differs from the reference af2.img (%d bytes)" % REF_IMAGE_SIZE)

    if a.json:
        summary = dict(
            format=le.fmt,
            source=os.path.abspath(a.exe),
            image_base=lo, image_size=len(img),
            entry=le.entry(objs), stack=le.stack(objs),
            decoded=decoded,
            objects=[dict(index=o["index"], addr=o["addr"], vsize=o["vsize"],
                          flags=o["flags"], base=o["base"],
                          page_index=o["page_index"], npages=o["npages"]) for o in objs],
            fixups=relocs)
        if le.fmt == "FLAT":
            summary["trailer"] = dict(size=le.trailer,
                                      file_offset=le.trailer_off,
                                      reloc_list=le.reloc_table)
        jdir = os.path.dirname(os.path.abspath(a.json))
        if jdir:
            os.makedirs(jdir, exist_ok=True)
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump(summary, fh, indent=1)
        print("[*] wrote %s" % a.json)

    if a.compare:
        compare_images(a.compare, img)
        if le.fmt == "FLAT":
            compare_relocations(a.compare, le, img)
    return 0


if __name__ == "__main__":
    sys.exit(main())



