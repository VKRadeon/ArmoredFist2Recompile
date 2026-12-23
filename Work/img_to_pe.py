"""img_to_pe.py - wrap a flat 32-bit game image as a minimal PE32.

The af2_103.img that tools/extract_af2.py writes is a flat memory image, the
same layout as v1.00's AF2/work/af2.img: byte i of the file is the byte at
linked address i (image base 0).  disasm32 and run_lift only read PE, so the
image is wrapped the way v1.00's AF2/work/af2.pe.exe was (same size, same
layout):

    image base 0, one executable section mapped at RVA 0x1000 whose raw data
    is image[0x1000:].  The PE headers occupy RVA 0..0xFFF, so skipping that
    one page puts every image byte at its own virtual address (VA == file
    offset) - the layout the v1.00 catalog was built from: code range starts
    at 0x1000, the entry point is 0x1295, the first function is 0x1231, and
    run_lift reads instruction bytes straight out of the .img at the VA.

With the v1.00 image (1 473 012 bytes) this reproduces af2.pe.exe's exact
size: 0x200 header + align(0x1679F4 - 0x1000, 0x200) = 0x166C00 bytes.

Usage:
    python img_to_pe.py <flat.img> <out.pe.exe> [--entry 0x1295]
"""
import argparse
import struct

FA, SA = 0x200, 0x1000          # FileAlignment, SectionAlignment
MAP_RVA = 0x1000                # RVA at which image offset 0x1000 is mapped


def align(v, a):
    return (v + a - 1) & ~(a - 1)


def wrap(img, entry=0x1295):
    data = bytes(img[MAP_RVA:])
    if len(data) < 0x200:
        raise SystemExit("image too small: %d bytes (want more than %#x)"
                         % (len(img), MAP_RVA))
    if not MAP_RVA <= entry < MAP_RVA + len(data):
        raise SystemExit("entry %#x is outside the mapped range %#x..%#x"
                         % (entry, MAP_RVA, MAP_RVA + len(data)))
    hdr_size = align(0x40 + 4 + 20 + 0xE0 + 40, FA)     # one section: 0x200
    size_of_image = align(MAP_RVA + len(data), SA)
    raw_size = align(len(data), FA)

    out = bytearray(hdr_size)
    out[0:2] = b"MZ"
    struct.pack_into("<I", out, 0x3C, 0x40)
    out[0x40:0x44] = b"PE\0\0"
    struct.pack_into("<HHIIIHH", out, 0x44, 0x14C, 1, 0, 0, 0, 0xE0, 0x0102)
    # PE32 optional header, same field values le_parse.to_pe() writes
    fmt = "<HBB" + "I" * 9 + "H" * 6 + "I" * 4 + "H" * 2 + "I" * 6
    opt = struct.pack(fmt,
                      0x10B, 6, 0, len(data), 0, 0,
                      entry, MAP_RVA, MAP_RVA, 0, SA, FA,
                      4, 0, 0, 0, 4, 0, 0, size_of_image, hdr_size, 0, 3, 0,
                      0x100000, 0x1000, 0x100000, 0x1000, 0, 16)
    opt += b"\0" * (16 * 8)                         # no data directories
    out[0x58:0x58 + len(opt)] = opt
    struct.pack_into("<8sIIIIIIHHI", out, 0x58 + 0xE0,
                     b".flat\0\0\0", len(data), MAP_RVA, raw_size, hdr_size,
                     0, 0, 0, 0, 0x60000020)        # code | execute | read
    out += data + b"\0" * (raw_size - len(data))
    return bytes(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("img", help="flat image (extract_af2.py output)")
    ap.add_argument("out", help="PE32 to write")
    ap.add_argument("--entry", type=lambda s: int(s, 0), default=0x1295,
                    help="entry point VA (default: %(default)#x)")
    a = ap.parse_args(argv)
    with open(a.img, "rb") as fh:
        img = fh.read()
    pe = wrap(img, a.entry)
    with open(a.out, "wb") as fh:
        fh.write(pe)
    print("[*] %s: %d bytes -> %s: %d bytes (image mapped at VA %#x..%#x, "
          "entry %#x)" % (a.img, len(img), a.out, len(pe), MAP_RVA, len(img),
                          a.entry))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
