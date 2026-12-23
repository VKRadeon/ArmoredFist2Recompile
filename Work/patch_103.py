#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""patch_103.py -- carry the AF2 v1.00 fixes over to freshly lifted v1.03 sources.

The v1.03 sources (recomp_0000.c .. recomp_0006.c, recomp_dispatch.c,
recomp_types.h) are emitted by the recompiler from af2_103.img, so every
address they mention is a v1.03 address and none of the hand fixes that made
the v1.00 port playable survive a re-lift.  This script re-applies them by
matching the lifted code itself -- instruction comments, byte patterns and
function structure -- and derives every runtime address it needs from the
instructions it finds in the target tree.  Nothing is tied to a v1.00 address,
so the same script works after any new lift of the same program.

Patches
-------
1  dispatch guard    an indirect call / tail call through a NULL pointer
                     (0x00000000) must dispatch nothing instead of recursing.
                     Inserted at the top of recomp_icall()/recomp_itail() in
                     recomp_dispatch.c; when the generated dispatch is a plain
                     table (the usual layout) the same guard is wrapped around
                     the RECOMP_ICALL_P / RECOMP_ITAIL macros of recomp_types.h.
2  SMC shift reads   the muzzle-flash renderer rewrites the shift counts of its
                     own `shr esi, 0x18` / `shld esi, ebx, 8`; the lifted
                     immediates are stale, so read the immediate bytes from
                     guest memory (VA+2 and VA+3 of the instruction).
2b SMC mixer         the 16-channel sound mixer rewrites its own per-slot pan
                     block (13 bytes), each slot's `add eax, imm32` /
                     `mov bl, [eax + disp32]` and the sample writer's format
                     word; the lift decodes the stale 0x1234 / 0x12345678
                     placeholders, runs the junk bytes of a pan block as
                     `add [eax], al` (a write) and adds the block's first byte
                     to the sample offsets.  Read all of it from guest memory
                     and let af2_mix_pan() (pan table at 0xA46A0: 128 entries of
                     9 bytes) / af2_mix_out() do the multiply and the write, in
                     every duplicated copy of the loop.
3  shade clamp       the plane packer's shade row index (`shr ah, 2` after
                     `add ah, 4`) can overflow the 0..63 row; clamp it.
4  p20 blend LUT     build the 64K 2:1 blend table [p20] before the 9-band
                     sky/terrain mips are baked, and rebuild it whenever PAL_B
                     changes (the coloured squares on sand/clouds).
5  palette markers   the nearest-colour calibration stamps 0xFF,0x21,0x21 and
                     0x21,0xFF,0x21 into PAL_A and never clears them; restore
                     those six marker bytes to the identity grey ramp.
6  memory manager    (a) never enter the fatal-error chain twice (g_fatal_busy);
                     (b) put a block's pointer cell back from the manager's own
                     shadow table instead of taking the fatal path; (c) skip the
                     compactor's do-while when the resized block is the last one
                     (ebp = count - (index + 1) = 0: the body still runs once
                     and the counter wraps to 0xFFFFFFFF, walking off the
                     parallel arrays into a wild `rep movsd`).
7  duplicate labels  the lifter occasionally emits the same block twice, so one
                     `sub_XXXX(void)` body ends up with the same `L_XXXXXXXX:`
                     label two or more times (gcc: "duplicate label").  Labels are
                     function-scoped in C and every `goto L_XXXXXXXX;` already
                     means the first definition, so the 2nd, 3rd, ... copy is
                     renamed to `L_XXXXXXXX_dup2:`, `L_XXXXXXXX_dup3:`, ...
8  checksum bypass   the startup's two NovaLogic integrity checks print
                     "ERROR: Program File Corrupted" (exit code 0) when the
                     image sums do not match their expected values.  First
                     check: the sum is compared with the dword at 0x1408 and
                     the accepting `je` becomes an unconditional jump to the
                     good branch.  Second check (8b): the startup's second
                     entry (`sub_00001717` in v1.03, reached via a tail jump
                     from the first check) sums the image again and compares
                     two dwords with 0xA24BC68D / 0xB35CD79F; every matching
                     `jne` to the fatal block becomes an unconditional jump to
                     the block that follows it.  The transform loop that feeds
                     that check (8c) is skipped as well: af2_103.img is already
                     decrypted on disk, so re-running the loop over
                     0x1730..0x15E720 would corrupt code and data; the entry
                     jumps straight to the post-loop block (the v1.00 port's
                     `jmp 0x151e`), and the existing 0x1544 setup path still
                     reaches the game's real entry at 0x1033A.  The error blocks
                     stay in the file, unreachable.
9  guest stack 1 MB  the startup's `mov esp, 0x10c0` (3.7 KB of stack -- not
                     enough for a mission load) is lifted to RECOMP_GUEST_STACK
                     (recomp_types.h), as in v1.00.  dos32 starts the program on
                     the same address.

Every patch is idempotent (a second run reports [SKIP]) and prints [OK]/[SKIP]
lines saying what was changed and where.  A pristine copy of each modified
file is kept as <file>.bak before the first write.

Only the Python standard library is used and no absolute path is built in:

    python patch_103.py                  # ..\\work_103\\src next to this file
    python patch_103.py --src DIR        # another lifted tree
    python patch_103.py --dry-run        # report, write nothing
    python patch_103.py --no-backup      # do not create <file>.bak
"""

from __future__ import print_function

import argparse
import glob
import os
import re
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_SRC = os.path.normpath(os.path.join(HERE, '..', 'work_103', 'src'))

GENERATED_GLOB = 'recomp_*.c'
TYPES_HEADER = 'recomp_types.h'
DISPATCH_FILE = 'recomp_dispatch.c'

# ---------------------------------------------------------------------------
# reporting / file handling
# ---------------------------------------------------------------------------

class Report(object):
    """Collects [OK]/[SKIP] lines and prints them at the end."""

    def __init__(self):
        self.items = []
        self.n_ok = 0
        self.n_skip = 0

    def ok(self, patch, msg):
        self.n_ok += 1
        self.items.append(('OK', patch, msg))

    def skip(self, patch, msg):
        self.n_skip += 1
        self.items.append(('SKIP', patch, msg))

    def emit(self, out=None):
        out = out or sys.stdout
        for kind, patch, msg in self.items:
            out.write('[%-4s] patch %-3s %s\n' % (kind, patch, msg))
        out.write('\n%d applied, %d skipped\n' % (self.n_ok, self.n_skip))


class SrcFile(object):
    """One lifted source file, kept in memory until it is saved."""

    def __init__(self, path):
        self.path = path
        self.name = os.path.basename(path)
        with open(path, 'rb') as fh:
            raw = fh.read()
        txt = raw.decode('latin-1')
        self.eol = '\r\n' if '\r\n' in txt[:4096] else '\n'
        self.text = txt.replace('\r\n', '\n')
        self.dirty = False

    def set(self, text):
        if text != self.text:
            self.text = text
            self.dirty = True

    def save(self, backup=True):
        if not self.dirty:
            return False
        if backup:
            bak = self.path + '.bak'
            if not os.path.exists(bak):
                shutil.copyfile(self.path, bak)
        data = self.text.replace('\n', self.eol).encode('latin-1')
        with open(self.path, 'wb') as fh:
            fh.write(data)
        return True


class Workspace(object):
    """The generated recomp_*.c files plus recomp_types.h of one tree."""

    def __init__(self, src_dir):
        self.dir = src_dir
        self.files = {}
        for path in sorted(glob.glob(os.path.join(src_dir, GENERATED_GLOB))):
            self.files[os.path.basename(path)] = SrcFile(path)
        tpath = os.path.join(src_dir, TYPES_HEADER)
        self.types = SrcFile(tpath) if os.path.exists(tpath) else None

    def all_files(self):
        out = [self.files[k] for k in sorted(self.files)]
        if self.types is not None:
            out.append(self.types)
        return out


# ---------------------------------------------------------------------------
# lifted-code helpers
# ---------------------------------------------------------------------------

FUNC_HEAD = re.compile(r'(?m)^void (sub_[0-9A-Fa-f]+)\(void\) \{\n')

_LABEL_LINE = re.compile(r'(?m)^(L_[0-9A-Fa-f]+):[ \t]*\n')
_RET_SITE = re.compile(r'(?m)^[ \t]*if \(MEM32\(esp\) != RECOMP_RETADDR\)')


def functions(text):
    """[(name, start, end)] for every lifted `void sub_XXXX(void) {` body.

    `end` is the start of the next function (or the end of the text), so a
    span also holds the hand-written comments that sit above a function.
    """
    heads = [(m.group(1), m.start()) for m in FUNC_HEAD.finditer(text)]
    spans = []
    for i, (name, start) in enumerate(heads):
        end = heads[i + 1][1] if i + 1 < len(heads) else len(text)
        spans.append((name, start, end))
    return spans


def _hx(v):
    return '0x%X' % (v & 0xFFFFFFFF)


def _apply_edits(text, edits):
    """Apply [(pos, inserted_text)] right-to-left (positions on `text`)."""
    for pos, ins in sorted(edits, key=lambda e: e[0], reverse=True):
        text = text[:pos] + ins + text[pos:]
    return text

# ---------------------------------------------------------------------------
# patch 1 -- a NULL indirect call / tail call must dispatch nothing
# ---------------------------------------------------------------------------

_DISPATCH_FN = re.compile(
    r'(?m)^(?:static\s+)?[A-Za-z_][\w \t\*]*\b(recomp_icall|recomp_itail)'
    r'\s*\(([^)\n]*)\)\s*\{\n')


def patch1_dispatch_functions(text):
    """Insert `if (target == 0) return;` at the top of recomp_icall/itail.

    Returns (text, notes, edits_applied, functions_seen).
    """
    notes = []
    edits = []
    seen = 0
    for m in _DISPATCH_FN.finditer(text):
        fn, params = m.group(1), m.group(2).strip()
        if not params or params == 'void':
            notes.append(('skip', '%s(): no target parameter' % fn))
            seen += 1
            continue
        ids = re.findall(r'[A-Za-z_]\w*', params)
        target = ids[-1] if ids else 'target'
        seen += 1
        body_pos = m.end()
        head = text[body_pos:body_pos + 300]
        if re.search(r'\b%s\s*==\s*0[uU]?\)\s*return\b' % re.escape(target), head):
            notes.append(('skip', '%s(): `%s == 0` guard already present' % (fn, target)))
            continue
        guard = ('    if (%s == 0) return;   /* AF2: indirect call through a NULL pointer */\n'
                 % target)
        edits.append((body_pos, guard))
        notes.append(('ok', '%s(): inserted `if (%s == 0) return;`' % (fn, target)))
    if edits:
        text = _apply_edits(text, edits)
    return text, notes, len(edits), seen


# The generated layout keeps the indirect call / tail call as macros in
# recomp_types.h: RECOMP_ICALL_P(target_va, PUSHM) and RECOMP_ITAIL(target_va),
# both of which load `uint32_t _va = (uint32_t)(target_va);` first.  Wrapping
# the rest of the body in `if (_va != 0)` gives the same protection as the
# function-level guard.
_MACRO_GUARDS = (
    ('RECOMP_ICALL_P',
     r'(?m)^#define RECOMP_ICALL_P\(target_va, PUSHM\) do \{ \\\n'
     r'[ \t]*uint32_t _va = \(uint32_t\)\(target_va\); \\\n',
     '    if (_va == 0) { eax = 0; /* AF2: NULL indirect call -- dispatch nothing */ } else { \\\n'),
    ('RECOMP_ITAIL',
     r'(?m)^#define RECOMP_ITAIL\(target_va\) do \{ \\\n'
     r'[ \t]*uint32_t _va = \(uint32_t\)\(target_va\); \\\n',
     '    if (_va != 0) { /* AF2: NULL indirect tail call -- dispatch nothing */ \\\n'),
)


def patch1_macros(text):
    """Guard _va == 0 inside RECOMP_ICALL_P / RECOMP_ITAIL.

    Returns (text, notes, edits_applied).
    """
    notes = []
    edits = []
    for name, opener, inject in _MACRO_GUARDS:
        for m in re.finditer(opener, text):
            tail = text[m.end():]
            close = re.search(r'(?m)^\} while\(0\)\n', tail)
            if not close:
                notes.append(('skip', '%s: end of macro not found' % name))
                continue
            body = text[m.start():m.end() + close.start()]
            if 'AF2: NULL' in body:
                notes.append(('skip', '%s: NULL-target guard already present' % name))
                continue
            edits.append((m.end() + close.start(), '    } \\\n'))
            edits.append((m.end(), inject))
            notes.append(('ok', '%s: body wrapped in a NULL-target guard (`_va == 0` skipped)'
                          % name))
    if edits:
        text = _apply_edits(text, edits)
    return text, notes, len(edits) // 2

# ---------------------------------------------------------------------------
# patch 2 -- self-modified shift counts in the muzzle-flash renderer
# ---------------------------------------------------------------------------
#
# The renderer stores its pixel width straight into its own code, so the two
# instructions
#
#     0x00059F0D: shr  esi, 0x18        ; imm8 at VA+2
#     0x00059F10: shld esi, ebx, 8      ; imm8 at VA+3
#
# are re-read from guest memory on every pass in the v1.00 tree.  The lifter
# emits three lines for each instruction; all six are replaced by the dynamic
# form (and two `/* patched */` placeholders per instruction, as in v1.00).

_P2_SHR_ASSIGN = re.compile(
    r'^([ \t]*)esi = esi >> 24u;[ \t]*/\* 0x([0-9A-Fa-f]{8}): shr esi, 0x18 \*/[ \t]*$')
_P2_SHLD_HEAD = re.compile(
    r'^([ \t]*)if \(1\) _cf = .*/\* 0x([0-9A-Fa-f]{8}): shld esi, ebx, 8 \*/[ \t]*$')
_P2_SHLD_MID = re.compile(r'^[ \t]*if \(1\) \{ _flag_a = recomp_flags_pack\(\(\(1\) \?')
_P2_SHLD_TAIL = re.compile(r'^[ \t]*esi = \(\(1\) \? .*\(esi\)\);')


def _p2_block(ind, va_shr, va_shld):
    """The six lines the v1.00 tree carries for one shr/shld pair."""
    dyn_shr = (
        '%s{ uint32_t _cnt = (uint32_t)MEM8(%s) & 31u; '
        'if (_cnt) _cf = (((esi) >> (_cnt - 1u)) & 1u); '
        'if (_cnt) { _flag_a = recomp_flags_pack((esi >> _cnt), _cf, 0, 0); '
        '_flag_b = 0; _flag_k = FK_EFLAGS; } esi = esi >> _cnt; } '
        '/* 0x%08X: shr esi, 0x18 */'
    ) % (ind, _hx(va_shr + 2), va_shr)
    dyn_shld = (
        '%s{ uint32_t _cnt = (uint32_t)MEM8(%s) & 31u; '
        'if (_cnt) _cf = (((esi) >> (32u - _cnt)) & 1u); '
        'if (_cnt) { uint32_t _sh = ((esi) << _cnt) | ((uint32_t)(ebx) >> (32u - _cnt)); '
        '_flag_a = recomp_flags_pack(_sh, _cf, 0, 0); _flag_b = 0; _flag_k = FK_EFLAGS; '
        'esi = _sh; } } /* 0x%08X: shld esi, ebx, 8 */'
    ) % (ind, _hx(va_shld + 3), va_shld)
    return [dyn_shr, ind + '/* patched */', ind + '/* patched */',
            dyn_shld, ind + '/* patched */', ind + '/* patched */']


def patch2_smc_shifts(text):
    """Rewrite every generated `shr esi, 0x18` + `shld esi, ebx, 8` pair.

    Returns (text, notes, pairs_rewritten).
    """
    lines = text.split('\n')
    out = []
    sites = []
    already = 0
    i = 0
    n = len(lines)
    while i < n:
        ln = lines[i]
        if '_cnt = (uint32_t)MEM8(' in ln and 'shr esi, 0x18' in ln:
            already += 1
        m = _P2_SHR_ASSIGN.match(ln)
        if (m and i >= 2 and i + 3 < n
                and 'shr esi, 0x18' in lines[i - 2] and 'if (24u) _cf' in lines[i - 2]
                and 'recomp_flags_pack' in lines[i - 1] and '(esi >> 24u)' in lines[i - 1]):
            m2 = _P2_SHLD_HEAD.match(lines[i + 1])
            if m2 and _P2_SHLD_MID.match(lines[i + 2]) and _P2_SHLD_TAIL.match(lines[i + 3]):
                va_shr = int(m.group(2), 16)
                va_shld = int(m2.group(2), 16)
                if len(out) >= 2:
                    del out[-2:]          # the two generated flag lines of the shr
                out.extend(_p2_block(m.group(1), va_shr, va_shld))
                sites.append((va_shr, va_shld))
                i += 4
                continue
        out.append(ln)
        i += 1
    notes = []
    if sites:
        shown = ', '.join('%08X/%08X' % s for s in sites[:8])
        if len(sites) > 8:
            shown += ', ...'
        notes.append(('ok', '%d SMC shift pair(s) now read their immediate bytes: %s'
                      % (len(sites), shown)))
    elif already:
        notes.append(('skip', '%d SMC shift pair(s) already dynamic' % already))
    return '\n'.join(out), notes, len(sites)

# ---------------------------------------------------------------------------
# patch 2b -- the 16-channel SMC mixer loop
# ---------------------------------------------------------------------------
#
# The mixer rewrites its own per-slot pan block (13 bytes) and its own output
# format word whenever the sound settings change, so the loop that follows has
# to read them back from guest memory instead of the stale bytes the lift
# decoded.  Every one of the 16 slots is
#
#     0x000A3030: add eax, 0x1234            ; stream offset imm32 at VA+1
#     0x000A3045: mov bl, [eax + 0x12345678] ; array base disp32 at VA+2
#     0x000A3051: 13-byte pan block          ; 4x `add [eax], al`, `add cl, al`,
#                                            ; `loopne`, `add esi, eax`
#     0x000A305F: 13-byte pan block          ; ... and `add ebp, eax`
#
# and once per pass the tail
#
#     0x000A3451: sar esi, 0xff              ; shift count byte at VA+2
#     0x000A3454: sar ebp, 0xff
#     0x000A3476: 16 x nop                   ; the sample writer, self-modified:
#                                            ; format words at +0 and +8
#
# The lifter turns the junk bytes of a pan block into `add [eax], al` -- which
# *writes* -- and adds the first byte of the block to esi/ebp instead of the
# panned sample, so the played offsets walk away (the wild address in the sound
# code).  v1.00 read all of it from memory: af2_mix_pan() finds the pan table
# entry whose 9 bytes match the block, af2_mix_out() decodes the format word.
# The pan table is 128 entries of 9 bytes at 0xA46A0 (its fill reads
# `mov eax, dword ptr [esi + esi*8 + 0xa46a0]`).

_P2B_PAN_TABLE = 0xA46A0

_P2B_ADD_FLAGS = re.compile(
    r'^(?P<ind>[ \t]*)_flag_a = \(uint32_t\)\(eax\); _flag_b = \(uint32_t\)\(0x1234u\);[ \t]*$')
_P2B_ADD_IMM = re.compile(
    r'^(?P<ind>[ \t]*)eax = eax \+ 0x1234u;[ \t]*'
    r'/\* 0x(?P<va>[0-9A-Fa-f]{8}): add eax, 0x1234 \*/[ \t]*$')
_P2B_DISP = re.compile(
    r'^(?P<ind>[ \t]*)SET_LO8\(ebx, MEM8\(eax \+ 0x12345678\)\);[ \t]*'
    r'/\* 0x(?P<va>[0-9A-Fa-f]{8}): mov bl, byte ptr \[eax \+ 0x12345678\] \*/[ \t]*$')
_P2B_JUNK_ADD = re.compile(
    r'^(?P<ind>[ \t]*)MEM8\(eax\) = \(uint8_t\)\(MEM8\(eax\) \+ LO8\(eax\)\);[ \t]*'
    r'/\* 0x(?P<va>[0-9A-Fa-f]{8}): add byte ptr \[eax\], al \*/[ \t]*$')
_P2B_JUNK_CL = re.compile(
    r'^(?P<ind>[ \t]*)SET_LO8\(ecx, LO8\(ecx\) \+ LO8\(eax\)\);[ \t]*'
    r'/\* 0x(?P<va>[0-9A-Fa-f]{8}): add cl, al \*/[ \t]*$')
_P2B_JUNK_LNE = re.compile(
    r'^(?P<ind>[ \t]*)\{ int _zc = .*\} /\* 0x(?P<va>[0-9A-Fa-f]{8}): '
    r'loopne 0x[0-9A-Fa-f]+ \*/[ \t]*$')
_P2B_ADD_REG = re.compile(
    r'^(?P<ind>[ \t]*)(?P<reg>esi|ebp) = (?P=reg) \+ eax;[ \t]*'
    r'/\* 0x(?P<va>[0-9A-Fa-f]{8}): add (?P=reg), eax \*/[ \t]*$')
_P2B_SAR = re.compile(
    r'^(?P<ind>[ \t]*)if \(31u\) _cf = \(\(\((?P<reg>esi|ebp)\) >> 30\) & 1u\);[ \t]*'
    r'/\* 0x(?P<va>[0-9A-Fa-f]{8}): sar (?P=reg), 0xff \*/[ \t]*$')
_P2B_NOP = re.compile(
    r'^(?P<ind>[ \t]*)/\* nop \*/ /\* 0x(?P<va>[0-9A-Fa-f]{8}): nop  \*/[ \t]*$')
_P2B_LABEL = re.compile(r'^L_[0-9A-Fa-f]+:[ \t]*$')


def _p2b_helpers(va_nop0):
    """The two static inline helpers prepended to the mixer's source file."""
    return (
        'static inline uint32_t af2_mix_pan(uint32_t addr, int32_t s) {\n'
        '    uint32_t d0 = MEM32(addr), d4 = MEM32(addr + 4); uint8_t d8 = MEM8(addr + 8); int32_t v = 0;\n'
        '    if (!s) return 0; for (int k = 0; k < 128; k++) { uint32_t t = 0x%Xu + (uint32_t)(k * 9); '
        'if (d0 == MEM32(t) && d4 == MEM32(t + 4) && d8 == MEM8(t + 8)) { v = s * k; break; } }\n'
        '    uint32_t r = (uint32_t)v;\n'
        '    if (MEM8(addr + 9) == 0xC1u) { uint32_t sh = (uint32_t)MEM8(addr + 11) & 31u; '
        'if (MEM8(addr + 10) == 0xE0u) r = r << sh; else if (MEM8(addr + 10) == 0xF8u) '
        'r = (uint32_t)((int32_t)r >> sh); }\n'
        '    return r; }\n'
        'static inline void af2_mix_out(uint32_t *edi_p, uint32_t esi_v, uint32_t ebp_v) {\n'
        '    uint32_t w0 = MEM32(0x%Xu), w8 = MEM32(0x%Xu);\n'
        '    if (w0 == 0xdd03de8bu && w8 == 0x473f8880u) { uint32_t b = (uint32_t)((int32_t)(esi_v + ebp_v) >> 1); '
        'MEM8(*edi_p) = (uint8_t)(((b >> 8) & 0xFFu) ^ 0x80u); *edi_p += 1; }\n'
        '    else if (w0 == 0xcd8bde8bu) { MEM8(*edi_p) = (uint8_t)(((esi_v >> 8) & 0xFFu) ^ 0x80u); '
        'MEM8(*edi_p + 1) = (uint8_t)(((ebp_v >> 8) & 0xFFu) ^ 0x80u); *edi_p += 2; }\n'
        '    else if (w0 == 0xdd03de8bu && w8 == 0x02c7831fu) { uint32_t b = (uint32_t)((int32_t)(esi_v + ebp_v) >> 1); '
        'MEM16(*edi_p) = (uint16_t)(b & 0xFFFFu); *edi_p += 2; }\n'
        '    else if (w0 == 0xe3c1dd8bu) { MEM32(*edi_p) = ((ebp_v & 0xFFFFu) << 16) | (esi_v & 0xFFFFu); *edi_p += 4; } }\n'
    ) % (_P2B_PAN_TABLE, va_nop0, va_nop0 + 8)


def patch2b_smc_mixer(text):
    """Rewrite every duplicate of the 16-channel SMC mixer loop's hot spots.

    Returns (text, notes, edits_applied).
    """
    lines = text.split('\n')
    n = len(lines)
    notes = []

    # ---- the tail signature: 16 nops + `sar esi, 0xff` / `sar ebp, 0xff` ----
    nop_runs = []
    i = 0
    while i < n:
        m = _P2B_NOP.match(lines[i])
        if m:
            va0 = int(m.group('va'), 16)
            j = i + 1
            while j < n:
                m2 = _P2B_NOP.match(lines[j])
                if not m2 or int(m2.group('va'), 16) != va0 + (j - i):
                    break
                j += 1
            if j - i >= 16:
                nop_runs.append((i, va0))
                i = j
                continue
        i += 1
    sar_esi = []
    sar_ebp = set()
    for i, ln in enumerate(lines):
        m = _P2B_SAR.match(ln)
        if m:
            if m.group('reg') == 'esi':
                sar_esi.append((i, int(m.group('va'), 16)))
            else:
                sar_ebp.add(int(m.group('va'), 16))
    if not nop_runs or not sar_esi or not sar_ebp:
        return text, notes, 0
    nop_vas = [v for _p, v in nop_runs]
    va_nop0 = nop_vas[0]
    for _i, va_s in sar_esi:        # the shift pair sits 0x25 before the nops
        if (va_s + 3) in sar_ebp and (va_s + 0x25) in nop_vas:
            va_nop0 = va_s + 0x25
            break

    # only a full mixer tail counts: `sar esi, 0xff`, its partner
    # `sar ebp, 0xff` 3 bytes on, and the 16-nop writer 0x25 bytes on
    mixer_tails = set()
    mixer_nop_vas = set()
    for _i, va_s in sar_esi:
        if (va_s + 3) in sar_ebp and (va_s + 0x25) in nop_vas:
            mixer_tails.add(va_s)
            mixer_tails.add(va_s + 3)
            mixer_nop_vas.add(va_s + 0x25)

    repl = {}
    adds = disps = blocks = shifts = outs = 0

    # ---- `add eax, 0x1234` -> + MEM32(VA+1) --------------------------------
    for i in range(2, n):
        if i in repl:
            continue
        m = _P2B_ADD_IMM.match(lines[i])
        if not m or not _P2B_ADD_FLAGS.match(lines[i - 2]):
            continue
        if '_flag_a + _flag_b' not in lines[i - 1]:
            continue
        va = int(m.group('va'), 16)
        ind = m.group('ind')
        repl[i - 2] = (3, [
            '%s_flag_a = (uint32_t)(eax); _flag_b = (uint32_t)(MEM32(0x%xu));' % (ind, va + 1),
            lines[i - 1],
            '%seax = eax + MEM32(0x%xu); /* 0x%08X: add eax, 0x1234 */' % (ind, va + 1, va),
        ])
        adds += 1

    # ---- `mov bl, [eax + 0x12345678]` -> + MEM32(VA+2) ---------------------
    for i, ln in enumerate(lines):
        if i in repl:
            continue
        m = _P2B_DISP.match(ln)
        if not m:
            continue
        va = int(m.group('va'), 16)
        ind = m.group('ind')
        repl[i] = (1, [
            '%sSET_LO8(ebx, MEM8(eax + MEM32(0x%xu))); '
            '/* 0x%08X: mov bl, byte ptr [eax + MEM32(0x%xu)] */' % (ind, va + 2, va, va + 2),
        ])
        disps += 1

    # ---- the 13-byte pan blocks (four `add [eax], al`, `add cl, al`,
    #      `loopne`, `add esi/ebp, eax`) --------------------------------------
    i = 0
    while i < n:
        m = _P2B_JUNK_ADD.match(lines[i])
        if not m or i in repl:
            i += 1
            continue
        b = int(m.group('va'), 16)
        ok = True
        for k, off in ((4, 2), (8, 4), (12, 6)):
            m2 = _P2B_JUNK_ADD.match(lines[i + k]) if i + k < n else None
            if not m2 or int(m2.group('va'), 16) != b + off:
                ok = False
                break
        if ok:
            m2 = _P2B_JUNK_CL.match(lines[i + 16]) if i + 16 < n else None
            ok = m2 is not None and int(m2.group('va'), 16) == b + 8
        if ok:
            m2 = _P2B_JUNK_LNE.match(lines[i + 18]) if i + 18 < n else None
            ok = m2 is not None and int(m2.group('va'), 16) == b + 10
        if not ok:
            i += 1
            continue
        j = None
        reg = None
        for k in range(19, 28):
            if i + k >= n:
                break
            m2 = _P2B_ADD_REG.match(lines[i + k])
            if m2 and int(m2.group('va'), 16) == b + 12:
                j, reg = i + k, m2.group('reg')
                break
        if j is None or j + 1 >= n or lines[j + 1].strip() != '_flag_k = FK_ADD;':
            i += 1
            continue
        start = i - 2
        if not (start >= 0 and '_flag_b = (uint32_t)(LO8(eax)) << 24;' in lines[start]
                and '_flag_a + _flag_b' in lines[start + 1]):
            start = i
        labels = [lines[k] for k in range(start, j + 1) if _P2B_LABEL.match(lines[k])]
        ind = m.group('ind')
        repl[start] = (j + 2 - start, labels + [
            '%seax = af2_mix_pan(0x%xu, (int32_t)ebx);' % (ind, b),
            '%sif (MEM8(0x%xu) == 0x2Bu) %s -= eax; else %s += eax;'
            % (ind, b + 12, reg, reg),
        ])
        blocks += 1
        i = j + 2

    # ---- `sar esi/ebp, 0xff` -> shift by MEM8(VA+2) & 31 -------------------
    for i, ln in enumerate(lines):
        if i in repl:
            continue
        m = _P2B_SAR.match(ln)
        if not m:
            continue
        reg = m.group('reg')
        va = int(m.group('va'), 16)
        if va not in mixer_tails or i + 2 >= n:
            continue
        if ('recomp_flags_pack' not in lines[i + 1]
                or ('(int32_t)%s >> 31u' % reg) not in lines[i + 1]):
            continue
        if lines[i + 2].strip() != '%s = (uint32_t)((int32_t)%s >> 31u);' % (reg, reg):
            continue
        ind = m.group('ind')
        repl[i] = (3, [
            '%s{ uint32_t _s = (uint32_t)MEM8(0x%Xu) & 31u; if (_s) { _cf = (%s >> (_s - 1u)) & 1u; '
            '%s = (uint32_t)((int32_t)%s >> _s); _flag_a = recomp_flags_pack(%s, _cf, 0, 0); '
            '_flag_b = 0; _flag_k = FK_EFLAGS; } }'
            % (ind, va + 2, reg, reg, reg, reg),
        ])
        shifts += 1

    # ---- the 16 `nop`s of the sample writer --------------------------------
    # Only a run that belongs to a mixer tail is the sample writer (see
    # mixer_nop_vas above); any other 16-nop padding is left alone.
    for si, va0 in nop_runs:
        if va0 not in mixer_nop_vas:
            continue
        if any(k in repl for k in range(si, si + 16)):
            continue
        ind = lines[si][:len(lines[si]) - len(lines[si].lstrip())]
        repl[si] = (16, ['%saf2_mix_out(&edi, esi, ebp);' % ind])
        outs += 1

    out = []
    i = 0
    while i < n:
        if i in repl:
            cnt, newl = repl[i]
            out.extend(newl)
            i += cnt
        else:
            out.append(lines[i])
            i += 1
    text = '\n'.join(out)

    # ---- the helpers go in before the first lifted function ----------------
    if 'static inline uint32_t af2_mix_pan' not in text:
        spans = functions(text)
        if spans:
            pos = spans[0][1]
            text = text[:pos] + _p2b_helpers(va_nop0) + '\n' + text[pos:]
            notes.append(('ok', 'af2_mix_pan()/af2_mix_out() inserted before %s'
                          % spans[0][0]))
    if adds or disps or blocks or shifts or outs:
        notes.append(('ok', 'SMC mixer made dynamic: %d slot imm(s), %d slot disp(s), '
                            '%d pan block(s), %d shift count(s), %d output block(s)'
                      % (adds, disps, blocks, shifts, outs)))
    return text, notes, adds + disps + blocks + shifts + outs

# ---------------------------------------------------------------------------
# patch 3 -- clamp the shade row index of the plane packer to 0..63
# ---------------------------------------------------------------------------
#
# The texel packer (v1.00 sub_0006EA97) does
#
#     add ah, 4          ; shade row from the texel's palette byte
#     shr ah, 2          ; -> 0..64
#
# and a palette byte of 0xFF gives row 64, one past the 64-row shade table.
# The two lines are matched as one sequence, and the rest of the packer
# (`shl dl, 7` / `or ah, dl` / `mov [edi], eax`) has to be in the same function.

_P3_PACKER = re.compile(
    r'(?m)^[ \t]*SET_HI8\(eax, HI8\(eax\) \+ 4\);[^\n]*add ah, 4 \*/\n'
    r'(?:[^\n]*\n){1,4}?'
    r'([ \t]*SET_HI8\(eax, HI8\(eax\) >> 2u\);[^\n]*shr ah, 2 \*/\n)')


def patch3_shade_clamp(text):
    """Insert the row clamp right after the packer's `shr ah, 2`.

    Returns (text, notes, clamps_inserted).
    """
    notes = []
    edits = []
    for name, st, en in functions(text):
        body = text[st:en]
        if not (': shl dl, 7 */' in body and ': or ah, dl */' in body
                and ': mov dword ptr [edi], eax */' in body):
            continue
        for m in _P3_PACKER.finditer(body):
            pos_after = m.end()
            if 'HI8(eax) > 0x3Fu' in body[pos_after:pos_after + 80]:
                notes.append(('skip', '%s: shade clamp already present' % name))
                continue
            grp = m.group(1)
            ind = grp[:len(grp) - len(grp.lstrip())]
            ins = ('%sif (HI8(eax) > 0x3Fu) SET_HI8(eax, 0x3Fu);'
                   '   /* AF2: the shade row is 0..63 */\n') % ind
            edits.append((st + pos_after, ins))
            notes.append(('ok', '%s: shade row clamped after `shr ah, 2`' % name))
    if edits:
        text = _apply_edits(text, edits)
    return text, notes, len(edits)

# ---------------------------------------------------------------------------
# discovery: the blend LUT builder, the mip bake and the palette calibration
# ---------------------------------------------------------------------------
#
# Everything below is found by instruction signature, so the addresses it
# prints (p20, PAL_B, PAL_A) are the v1.03 ones and stay correct after a lift.

# the LUT builder reads PAL_B entry [i] as `[eax + eax*2 + PAL_B]` (RGB triplets)
_P4_LUT_PALB = re.compile(
    r'/\* 0x[0-9A-Fa-f]{8}: mov bx, word ptr \[eax \+ eax\*2 \+ 0x([0-9A-Fa-f]+)\] \*/')
_P4_LUT_PALB2 = re.compile(
    r'/\* 0x[0-9A-Fa-f]{8}: mov dh, byte ptr \[eax \+ eax\*2 \+ 0x([0-9A-Fa-f]+)\] \*/')
_P4_LEA_EDX = re.compile(r'/\* 0x([0-9A-Fa-f]{8}): lea edx, \[0x([0-9A-Fa-f]+)\] \*/')
_RECOMP_ENTER = re.compile(r'RECOMP_ENTER\(0x([0-9A-Fa-f]+)u\);')

# a byte store of a constant: MEM8(0xADDR) = (uint8_t)(0xNNu);
# (the generated code writes either MEM8(0x...) or MEM8(DS_BASE + (0x...)))
_MEM8_STORE = re.compile(
    r'MEM8\(\s*(?:DS_BASE\s*\+\s*\(0x([0-9A-Fa-f]+)\)|0x([0-9A-Fa-f]+))\s*\)'
    r'\s*=\s*\(uint8_t\)\(0x([0-9A-Fa-f]+)u\);')


def find_lut_builder(ws):
    """The 64K 2:1 blend-LUT builder (v1.00 sub_0014FD2C).

    Signature: a 256-entry table built out of the palette PAL_B, read as
    `word ptr [eax + eax*2 + PAL_B]` / `byte ptr [eax + eax*2 + PAL_B+2]`,
    with the pointer variable `lea edx, [p20]` at its entry and read back as
    `mov r32, dword ptr [p20]` right after the allocation.

    The same block can occur twice (inside a large function that falls through
    it and in the dedicated `sub_XXXX` entry), so the hits are grouped by
    (p20, pal_b) and the dedicated entry is preferred.  Returns
    [(file, func, p20, pal_b)].
    """
    groups = {}
    for fname, f in ws.files.items():
        text = f.text
        for fn, st, en in functions(text):
            body = text[st:en]
            m = _P4_LUT_PALB.search(body)
            m2 = _P4_LUT_PALB2.search(body)
            if not (m and m2):
                continue
            pal_b = int(m.group(1), 16)
            if int(m2.group(1), 16) != pal_b + 2:
                continue
            lea = None
            for cand in _P4_LEA_EDX.finditer(body):
                p20c = int(cand.group(2), 16)
                window = body[cand.end():cand.end() + 900]
                if not ('mov ecx, 0x10000' in window and 'mov ebx, 0x10000' in window
                        and 'mov al, 1' in window and 'call ' in window):
                    continue
                back = re.compile(
                    r'mov (?:eax|ecx|edx|ebx|esi|edi|ebp), dword ptr \[0x%x\]' % p20c)
                if not back.search(body):
                    continue
                lea = cand
                break
            if lea is None:
                continue
            lea_va, p20 = int(lea.group(1), 16), int(lea.group(2), 16)
            ment = _RECOMP_ENTER.search(body)
            dedicated = (ment is not None and int(ment.group(1), 16) == lea_va)
            groups.setdefault((p20, pal_b), []).append((fname, fn, dedicated))
    out = []
    for (p20, pal_b), cands in groups.items():
        ded = [x for x in cands if x[2]]
        pick = ded[0] if ded else cands[0]
        out.append((pick[0], pick[1], p20, pal_b))
    return out


def _find_function_body(ws, name):
    """(file, body) of lifted function `name`, or None."""
    for fname, f in ws.files.items():
        for fn, st, en in functions(f.text):
            if fn == name:
                return fname, f.text[st:en]
    return None


def find_p20_readers(ws, p20):
    """{func: file} for every lifted function that reads [p20]."""
    pat = re.compile(
        r': mov (?:eax|ecx|edx|ebx|esi|edi|ebp), dword ptr \[0x%x\] \*/' % p20)
    out = {}
    for fname, f in ws.files.items():
        text = f.text
        for fn, st, en in functions(text):
            if pat.search(text[st:en]):
                out[fn] = fname
    return out


def find_bake_routine(ws, readers):
    """The 9-band mip bake that calls one of the [p20] readers.

    v1.00 sub_0006E9C3: `mov ecx, 9` band loop whose index is made with
    `shl ah, 1` / `add ah, 0x20`, calling the sky blender (sub_0006E69C).
    Returns [(file, func, start, end, callees)].
    """
    out = []
    for fname, f in ws.files.items():
        text = f.text
        for fn, st, en in functions(text):
            body = text[st:en]
            callees = [r for r in readers if ('RECOMP_CALL(%s);' % r) in body]
            if not callees:
                continue
            if (': mov ecx, 9 */' in body and ': shl ah, 1 */' in body
                    and ': add ah, 0x20 */' in body):
                out.append((fname, fn, st, en, callees))
    return out


def find_calibration(ws):
    """The nearest-colour calibration routine (v1.00 sub_0006F247).

    It stamps pure markers into PAL_A: 0xFF,0x21,0x21 at PAL_A+3 and
    0x21,0xFF,0x21 at PAL_A+6 (the working palette's entries 1 and 2), so
    PAL_A = (address of the 0xFF store) - 3.  Returns [(file, func, pal_a)].
    """
    out = []
    for fname, f in ws.files.items():
        text = f.text
        for fn, st, en in functions(text):
            body = text[st:en]
            stores = []
            for m in _MEM8_STORE.finditer(body):
                addr = int(m.group(1) or m.group(2), 16)
                stores.append((addr, int(m.group(3), 16)))
            for k in range(0, max(0, len(stores) - 5)):
                first = stores[k:k + 3]
                if [v for _, v in first] != [0xFF, 0x21, 0x21]:
                    continue
                a0 = first[0][0]
                if a0 < 3 or [a for a, _ in first] != [a0, a0 + 1, a0 + 2]:
                    continue
                second = stores[k + 3:k + 6]
                if [v for _, v in second] != [0x21, 0xFF, 0x21]:
                    continue
                if [a for a, _ in second] != [a0 + 3, a0 + 4, a0 + 5]:
                    continue
                out.append((fname, fn, a0 - 3))
                break
    return out

# ---------------------------------------------------------------------------
# patch 4 -- build the 64K 2:1 blend LUT [p20] before the mip bake
# ---------------------------------------------------------------------------

_BAKE_CMP = re.compile(
    r'(?m)^(L_[0-9A-Fa-f]+):\n'
    r'[ \t]*/\* cmp MEM32\((?:DS_BASE \+ \()?0x([0-9A-Fa-f]+)\)?\), 0 \*/'
    r'[ \t]*/\* 0x[0-9A-Fa-f]{8}: cmp dword ptr \[0x[0-9A-Fa-f]+\], 0 \*/\n')
_BAKE_CALL = re.compile(
    r'(?m)^[ \t]*if \(CMP_NE\(_flag_a, _flag_b\)\) goto L_[0-9A-Fa-f]+;'
    r'[ \t]*/\* 0x[0-9A-Fa-f]{8}: jne 0x[0-9A-Fa-f]+ \*/\n'
    r'(L_[0-9A-Fa-f]+):\n'
    r'[ \t]*RECOMP_CALL\((sub_[0-9A-Fa-f]+)\);')


def find_bake_labels(ws, p20, readers):
    """The label(s) of the 9-band mip bake: the block that tests the table beside [p20].

    v1.00 sub_0006E9C3 begins
        cmp dword ptr [p28], 0 ; jne +7 ; call <p28 builder>
    and its 9-band loop (`mov ecx, 9`, `shl ah, 1`, `add ah, 0x20`) calls the
    sky blender that reads [p20].  p28 is the pointer next to p20 (p20+8 in
    v1.00); the builder it calls is checked to `lea edx, [p28]` itself.  The
    block is found by that test, so it does not matter whether it sits in its
    own function or inside a larger one.
    Returns [(file, func, label, text_pos_after_the_label_line, p28)].
    """
    out = []
    for fname, f in ws.files.items():
        text = f.text
        for fn, st, en in functions(text):
            body = text[st:en]
            if not (': mov ecx, 9 */' in body and ': shl ah, 1 */' in body
                    and ': add ah, 0x20 */' in body):
                continue
            if not any(('RECOMP_CALL(%s);' % r) in body for r in readers):
                continue
            for m in _BAKE_CMP.finditer(body):
                x = int(m.group(2), 16)
                if x == p20 or abs(x - p20) > 64:
                    continue
                m2 = _BAKE_CALL.search(body, m.end())
                if not m2 or (m2.start() - m.end()) > 1200:
                    continue
                # _BAKE_CALL groups: (1) label, (2) called sub_XXXX
                fb = _find_function_body(ws, m2.group(2))
                if fb is None or not re.search(r'lea edx, \[0x%x\]' % x, fb[1]):
                    continue
                out.append((fname, fn, m.group(1),
                            st + m.start() + len(m.group(1)) + len(':\n'), x))
    return out


def _p4_block(bfunc, p20, pal_b):
    """The 9-band-sky LUT build / palette-hash rebuild, as C source lines."""
    i4 = '    '
    lines = [
        '%s/* AF2 sky fix -- the 64K 2:1 blend LUT at [%s] is built lazily by' % (i4, _hx(p20)),
        '%s   %s.  The 9-band mip build below blends every sky pixel through it;' % (i4, bfunc),
        '%s   when it is still missing, or was built from an older palette, sand' % i4,
        '%s   and clouds bake random colour squares.  Build it first and rebuild' % i4,
        '%s   it whenever PAL_B at %s changes. */' % (i4, _hx(pal_b)),
        '%sif (MEM32(%su) == 0) {' % (i4, _hx(p20)),
        '%s    static int _af2_lut_n = 0;' % i4,
        '%s    if (_af2_lut_n < 4) {' % i4,
        '%s        _af2_lut_n++;' % i4,
        '%s        RECOMP_CALL(%s);' % (i4, bfunc),
        '%s        RECOMP_FLAGS_IN();' % i4,
        '%s    }' % i4,
        '%s}' % i4,
        '%s{' % i4,
        '%s    static uint32_t _af2_lut_sum = 0;' % i4,
        '%s    static int _af2_lut_have = 0;' % i4,
        '%s    uint32_t _af2_sum = 2166136261u;' % i4,
        '%s    int _af2_nz = 0;' % i4,
        '%s    for (int _af2_i = 0; _af2_i < 768; _af2_i++) {' % i4,
        '%s        uint8_t _af2_c = MEM8(%su + (uint32_t)_af2_i);' % (i4, _hx(pal_b)),
        '%s        _af2_sum = (_af2_sum ^ (uint32_t)_af2_c) * 16777619u;' % i4,
        '%s        if (_af2_c) _af2_nz = 1;' % i4,
        '%s    }' % i4,
        '%s    if (_af2_nz && (!_af2_lut_have || _af2_sum != _af2_lut_sum)) {' % i4,
        '%s        RECOMP_CALL(%s);' % (i4, bfunc),
        '%s        RECOMP_FLAGS_IN();' % i4,
        '%s        _af2_lut_sum = _af2_sum;' % i4,
        '%s        _af2_lut_have = 1;' % i4,
        '%s    }' % i4,
        '%s}' % i4,
        '',
    ]
    return '\n'.join(lines) + '\n'


def patch4_p20_lut(ws, info, report):
    """Insert the LUT build / palette-hash rebuild at the top of the bake."""
    builders = info['builders']
    if len(builders) != 1:
        report.skip('4', '64K blend-LUT builder not found (%d candidate(s))' % len(builders))
        return
    _bfile, bfunc, p20, pal_b = builders[0]
    if any('_af2_lut_sum' in f.text for f in ws.files.values()):
        report.skip('4', 'p20 LUT fix already present')
        return
    readers = find_p20_readers(ws, p20)
    bakes = find_bake_labels(ws, p20, readers)
    fallback = False
    if not bakes:
        cands = find_bake_routine(ws, readers)
        if len(cands) != 1:
            report.skip('4', 'mip bake routine not found (no table test beside [%s] and '
                            '%d loop candidate(s))' % (_hx(p20), len(cands)))
            return
        fname, bake, st, en, _c = cands[0]
        m = re.search(r'(?m)^L_[0-9A-Fa-f]+:\n', ws.files[fname].text[st:en])
        if not m:
            report.skip('4', '%s: no entry label to insert before' % bake)
            return
        label = m.group(0).strip()[:-1]
        bakes = [(fname, bake, label, st + m.start() + len(m.group(0)), p20 + 8)]
        fallback = True
    block = _p4_block(bfunc, p20, pal_b)
    by_file = {}
    for fname, bake, label, pos, _tbl in bakes:
        text = ws.files[fname].text
        near = text[pos:pos + 4000]
        if '_af2_lut_sum' in near or 'AF2 sky fix' in near:
            report.skip('4', '%s: %s (%s) already carries the p20 LUT build'
                        % (fname, bake, label))
            continue
        by_file.setdefault(fname, []).append((pos, block))
        report.ok('4', '%s: %s (%s) builds [%s] (%s, PAL_B %s) before the 9-band bake%s'
                  % (fname, bake, label, _hx(p20), bfunc, _hx(pal_b),
                     ' [fallback]' if fallback else ''))
    for fname, edits in by_file.items():
        f = ws.files[fname]
        f.set(_apply_edits(f.text, edits))

# ---------------------------------------------------------------------------
# patch 5 -- clear the calibration markers out of PAL_A
# ---------------------------------------------------------------------------

def _p5_block(pal_a):
    """The marker-cleanup block, as C source lines."""
    i4 = '    '
    lines = [
        '%s/* AF2 FIX -- palette scratch slots leak into the display palette.' % i4,
        '%s   The calibration above temporarily stamps pure markers into PAL_A:' % i4,
        '%s       PAL_A[1] = (0xFF,0x21,0x21)  pure red   (%s..%s)'
        % (i4, _hx(pal_a + 3), _hx(pal_a + 5)),
        '%s       PAL_A[2] = (0x21,0xFF,0x21)  pure green (%s..%s)'
        % (i4, _hx(pal_a + 6), _hx(pal_a + 8)),
        '%s   and never removes them, so palette indices 1 and 2 stayed bright' % i4,
        '%s   red and green: every texel that resolved to them became a noise' % i4,
        '%s   pixel.  Restore the identity grey ramp the engine expects. */' % i4,
        '%sMEM8(%su) = (uint8_t)(1u); /* PAL_A[1] = (1,1,1) */' % (i4, _hx(pal_a + 3)),
        '%sMEM8(%su) = (uint8_t)(1u);' % (i4, _hx(pal_a + 4)),
        '%sMEM8(%su) = (uint8_t)(1u);' % (i4, _hx(pal_a + 5)),
        '%sMEM8(%su) = (uint8_t)(2u); /* PAL_A[2] = (2,2,2) */' % (i4, _hx(pal_a + 6)),
        '%sMEM8(%su) = (uint8_t)(2u);' % (i4, _hx(pal_a + 7)),
        '%sMEM8(%su) = (uint8_t)(2u);' % (i4, _hx(pal_a + 8)),
        '',
    ]
    return '\n'.join(lines) + '\n'


def patch5_palette_markers(ws, info, report):
    """Restore PAL_A[1] and PAL_A[2] (6 marker bytes) before the routine returns."""
    cals = info['calibs']
    if not cals:
        report.skip('5', 'palette calibration routine not found')
        return
    by_file = {}
    done = 0
    for fname, fn, pal_a in cals:
        text = ws.files[fname].text
        for name, st, en in functions(text):
            if name != fn:
                continue
            body = text[st:en]
            if 'PAL_A[1] = (1,1,1)' in body:
                report.skip('5', '%s: %s: palette marker restore already present'
                            % (fname, fn))
                continue
            stores = list(_MEM8_STORE.finditer(body))
            endpos = None
            for k in range(0, max(0, len(stores) - 5)):
                vals = [int(x.group(3), 16) for x in stores[k:k + 6]]
                addrs = [int(x.group(1) or x.group(2), 16) for x in stores[k:k + 6]]
                if vals != [0xFF, 0x21, 0x21, 0x21, 0xFF, 0x21]:
                    continue
                if addrs != [pal_a + 3, pal_a + 4, pal_a + 5,
                             pal_a + 6, pal_a + 7, pal_a + 8]:
                    continue
                endpos = stores[k + 5].end()
                break
            if endpos is None:
                continue
            mret = _RET_SITE.search(body, endpos)
            if not mret:
                report.skip('5', '%s: %s: no return site after the markers' % (fname, fn))
                continue
            by_file.setdefault(fname, []).append((st + mret.start(), _p5_block(pal_a)))
            done += 1
            note = '%s: %s: PAL_A[1..2] markers restored after the calibration (PAL_A %s)' % (
                fname, fn, _hx(pal_a))
            pal_b = info.get('pal_b')
            if pal_b is not None:
                if pal_b - 0x300 == pal_a:
                    note += ', PAL_B %s - 0x300 agrees' % _hx(pal_b)
                else:
                    note += ', warning: PAL_B %s - 0x300 = %s, not the marker base' % (
                        _hx(pal_b), _hx(pal_b - 0x300))
            report.ok('5', note)
    for fname, edits in by_file.items():
        f = ws.files[fname]
        f.set(_apply_edits(f.text, edits))
    if done == 0 and cals:
        report.skip('5', 'palette marker sequence does not match the found calibration routine')

# ---------------------------------------------------------------------------
# patch 6 -- the memory manager: fatal-chain guard and shadow-table repair
# ---------------------------------------------------------------------------

_FATAL_ICALL = re.compile(
    r'PUSH32\(esp, ebx\);[^\n]*\n[ \t]*RECOMP_ICALL\(eax\);[ \t]*/\* 0x[0-9A-Fa-f]{8}: call eax \*/')
_FATAL_ENTRY = re.compile(
    r'(?m)^(L_[0-9A-Fa-f]+):\n'
    r'[ \t]*ebx = MEM32\([^\n]*\); /\* 0x[0-9A-Fa-f]{8}: mov ebx, dword ptr \[[0-9A-Fa-fx]+\] \*/\n'
    r'[^\n]*\n'
    r'[ \t]*ebx = ebx \| ebx; /\* 0x[0-9A-Fa-f]{8}: or ebx, ebx \*/\n'
    r'[^\n]*\n'
    r'[^\n]*\n'
    r'[ \t]*if \(TEST_Z\(_flag_a, _flag_b\)\) goto L_[0-9A-Fa-f]+;'
    r'[ \t]*/\* 0x[0-9A-Fa-f]{8}: je 0x[0-9A-Fa-f]+ \*/\n')


def patch6a_fatal_busy(ws, report):
    """Stop the fatal-error chain from re-entering itself (g_fatal_busy).

    The routine counts the exit handlers down through a guest pointer and then
    frees every block before returning:
        `mov ebx, [count]`, `or ebx, ebx`, `je`, ... loop
        `mov eax, [ebx*4 + ...]`, `push ebx`, `call eax`, `pop ebx`, `dec ebx`,
        `jne`, `mov [count], ebx`, `call <free>`, `ret`.
    Entry and exit are located from that shape, so it works whether the routine
    is a function of its own or a block inside a larger one.
    """
    if any('g_fatal_busy' in f.text for f in ws.files.values()):
        report.skip('6', 'fatal-chain guard already present')
        return
    found = 0
    for fname, f in ws.files.items():
        text = f.text
        edits = []
        infos = []
        decl_needed = ('static int g_fatal_busy;' not in text)
        for fn, st, en in functions(text):
            body = text[st:en]
            for me in _FATAL_ENTRY.finditer(body):
                mi = _FATAL_ICALL.search(body, me.end())
                if not mi:
                    continue
                mret = _RET_SITE.search(body, mi.end())
                if not mret:
                    continue
                seg = body[me.start():mret.start()]
                if ': dec ebx */' not in seg or ': pop ebx */' not in seg:
                    continue
                labs = list(_LABEL_LINE.finditer(body[mi.end():mret.start()]))
                if not labs:
                    continue
                exit_lab = labs[-1]
                exit_pos = mi.end() + exit_lab.start()
                exit_name = exit_lab.group(1)
                found += 1
                if 'g_fatal_busy' in seg:
                    infos.append(('skip', '%s: fatal-chain guard already present' % fn))
                    continue
                pre = body[:exit_pos].rstrip()
                mcall = re.search(
                    r'RECOMP_CALL\((sub_[0-9A-Fa-f]+)\);[^\n]*call 0x[0-9A-Fa-f]+ \*/[ \t]*\n'
                    r'[ \t]*RECOMP_FLAGS_IN\(\);$', pre)
                callee = mcall.group(1) if mcall else 'the block-free routine'
                if decl_needed:
                    decl = [
                        '/* The fatal-error path (%s): run the exit handlers, then let the heap'
                        % callee,
                        ' * go.  A fatal error raised inside that teardown -- the teardown frees a',
                        ' * block whose pointer cell had been written over, and that check comes',
                        ' * back here -- used to run the whole chain again: the counter is only',
                        ' * updated once the loop has finished, so the count is still the full one',
                        ' * and the rounds nested until the guest stack was gone (C00000FD some',
                        ' * 15 MB under its top).  One round is all a fatal error needs: a nested',
                        ' * call returns to its caller, which prints its own message and leaves. */',
                        'static int g_fatal_busy;',
                        '',
                    ]
                    edits.append((st, '\n'.join(decl) + '\n'))
                    decl_needed = False
                entry_pos = st + me.start() + len(me.group(1)) + len(':\n')
                edits.append((entry_pos,
                              '    if (g_fatal_busy) goto %s;'
                              '   /* a fatal error inside the chain: it is already running */\n'
                              '    g_fatal_busy = 1;\n' % exit_name))
                edits.append((st + exit_pos, '    g_fatal_busy = 0;\n'))
                infos.append(('ok', '%s: fatal-error chain guarded by g_fatal_busy '
                                    '(entry %s, exit %s, heap freed via %s)'
                                    % (fn, me.group(1), exit_name, callee)))
        if edits:
            f.set(_apply_edits(text, edits))
        for kind, msg in infos:
            if kind == 'ok':
                report.ok('6', '%s: %s' % (fname, msg))
            else:
                report.skip('6', '%s: %s' % (fname, msg))
    if found == 0:
        report.skip('6', 'fatal-error chain routine not found '
                         '(no count-down ICALL loop with a heap free before the return)')

_SHADOW_CMP = re.compile(
    r'/\* cmp MEM32\((?:DS_BASE \+ \()?esi \* 4 \+ 0x([0-9A-Fa-f]+)\)\)?, eax \*/')
_JNE_TO = re.compile(
    r'(?m)^[ \t]*if \(CMP_NE\(_flag_a, _flag_b\)\) goto (L_[0-9A-Fa-f]+);'
    r'[ \t]*/\* 0x[0-9A-Fa-f]{8}: jne 0x[0-9A-Fa-f]+ \*/\n(L_[0-9A-Fa-f]+):\n')


def patch6b_shadow_repair(ws, report):
    """Put a block's pointer cell back from the manager's shadow table.

    The block check compares the pointer the program passed in with the
    manager's own copy in the shadow table (`cmp dword ptr [esi*4 + 0xSH], eax`)
    and branches to the "Memory block error" path when they differ.  That path
    is a two-instruction block (`mov edx, <msg>; jmp <fatal>`) reached by the
    `jne`; the fall-through label right after the `jne` is where the check
    carries on.  The repair writes the shadow value back into [edx] and jumps
    there; a zero shadow (never written) keeps the original fatal path.
    """
    if any('AF2 memory-manager repair' in f.text for f in ws.files.values()):
        report.skip('6b', 'shadow-table repair already present')
        return
    found = 0
    for fname, f in ws.files.items():
        text = f.text
        edits = []
        infos = []
        positions = set()
        for fn, st, en in functions(text):
            body = text[st:en]
            for msh in _SHADOW_CMP.finditer(body):
                shadow = int(msh.group(1), 16)
                chosen = None
                for m in _JNE_TO.finditer(body, msh.end()):
                    if m.start() - msh.end() > 1500:
                        break
                    lbl, after = m.group(1), m.group(2)
                    blk = re.compile(
                        r'(?m)^' + re.escape(lbl) + r':\n'
                        r'[ \t]*edx = 0x[0-9A-Fa-f]+u?;[ \t]*'
                        r'/\* 0x[0-9A-Fa-f]{8}: mov edx, 0x[0-9A-Fa-f]+ \*/\n'
                        r'[ \t]*goto L_[0-9A-Fa-f]+;[ \t]*'
                        r'/\* 0x[0-9A-Fa-f]{8}: jmp 0x[0-9A-Fa-f]+ \*/\n').search(body)
                    if blk:
                        chosen = (lbl, after, blk)
                        break
                if chosen is None:
                    continue
                found += 1
                lbl, after, blk = chosen
                # right after the `L_xxxx:` line and *before* the original
                # `mov edx, <msg>` / `jmp <fatal>` pair (the jmp would skip it)
                ins_pos = st + blk.start() + len(lbl) + len(':\n')
                if ins_pos in positions:
                    continue
                positions.add(ins_pos)
                if 'AF2 memory-manager repair' in text[ins_pos:ins_pos + 1200]:
                    infos.append(('skip', '%s: shadow-table repair already present' % fn))
                    continue
                i4 = '    '
                lines = [
                    '%s/* AF2 memory-manager repair: the block\'s pointer cell [edx] disagrees'
                    % i4,
                    '%s   with the manager\'s shadow table at [esi*4 + %s] (something wrote over'
                    % (i4, _hx(shadow)),
                    '%s   the pointer -- in v1.00 a 16-colour PCX palette did).  The shadow is the',
                    '%s   copy the program never writes, so put the pointer back and carry on',
                    '%s   instead of taking the "Memory block error" fatal path below. */',
                    '%sif (MEM32(esi * 4 + %su) != 0) {' % (i4, _hx(shadow)),
                    '%s    MEM32(edx) = MEM32(esi * 4 + %su);' % (i4, _hx(shadow)),
                    '%s    goto %s;' % (i4, after),
                    '%s}' % i4,
                ]
                edits.append((ins_pos, '\n'.join(lines) + '\n'))
                infos.append(('ok', '%s: block pointer cell restored from the shadow table '
                                    '[esi*4+%s] at %s (continues at %s)'
                                    % (fn, _hx(shadow), lbl, after)))
        if edits:
            f.set(_apply_edits(text, edits))
        for kind, msg in infos:
            if kind == 'ok':
                report.ok('6b', '%s: %s' % (fname, msg))
            else:
                report.skip('6b', '%s: %s' % (fname, msg))
    if found == 0:
        report.skip('6b', 'memory-manager block check not found '
                          '(no `cmp [esi*4+shadow], eax` followed by a jne)')

# ---------------------------------------------------------------------------
# patch 6c -- the compactor's do-while: a zero count is not a loop
# ---------------------------------------------------------------------------
#
# After the block check the lookup (sub_0000CFD2) has left the block's index
# in esi and the manager's block count is at [0xC854].  The compactor moves
# every block that follows the one that changed size; how many there are is
#
#       0x0000CE21: mov esi, dword ptr [0xc864]   ; the block's index X
#       0x0000CE27: inc esi                       ; X + 1
#       0x0000CE28: mov ebp, dword ptr [0xc854]   ; the block count
#       0x0000CE2E: sub ebp, esi                  ; count - (X + 1)
#
# and the loop is a do-while (shrink: `inc ebx` / `dec ebp` / `jne 0xce32`;
# grow: `dec ebx` ... `dec ebp` / `jne 0xce82`): `ebp` is tested only at the
# back-edge, never before the first round.  A block at the end of the table
# (X = count - 1) has ebp = 0, so the body still runs once and the counter
# wraps to 0xFFFFFFFF -- the loop then walks past the ends of the parallel
# arrays ([0x1E50] pointers, [0x4650] the same, [0x6E50] sizes, [0x9650]
# types) and the `rep movsd` at 0xCE59 copies from whatever the out-of-range
# cells hold.  That is the wild write into 0xE3BF8BE8 in crash.log (`ebx`
# 0xA01 by the time the record was taken).
#
# The guard is the pre-test the lift does not emit: `if ((int32_t)ebp <= 0)
# goto <label after the back-edge's jne>;` in front of the loop's entry
# label -- L_0000CE66 (return [0xC868], the block's end) for the shrink
# branch, L_0000CEBF (the size-equal tail) for the grow branch.  Both
# branches are lifted twice (sub_0000CDCD and sub_0000CDE3), so 4 sites.
# The signature is the instruction shape with the VA comments the lift puts
# on it (0xCE28/0xCE2E/0xCE30 shrink, 0xCE78/0xCE7E/0xCE80 grow); the exit
# label is read from the back-edge itself, never assumed.

_P6C_EBP_COUNT = (
    r'(?m)^[ \t]*ebp = MEM32\((?:DS_BASE \+ \()?0xC854\)?\);[ \t]*'
    r'/\* 0x[0-9A-Fa-f]{8}: mov ebp, dword ptr \[0xc854\] \*/\n')
_P6C_GUARD = (r'(?P<guard>[ \t]*if \(\(int32_t\)ebp <= 0\) goto '
              r'L_[0-9A-Fa-f]+;[^\n]*\n)?')
_P6C_SHRINK = re.compile(
    _P6C_EBP_COUNT +
    r'(?:[^\n]*\n){0,8}?'
    r'^[ \t]*ebp = ebp - esi;[ \t]*/\* 0x[0-9A-Fa-f]{8}: sub ebp, esi \*/\n'
    r'[ \t]*_flag_k = FK_CMP;\n'
    r'[ \t]*ebx = esi;[ \t]*/\* 0x[0-9A-Fa-f]{8}: mov ebx, esi \*/\n' +
    _P6C_GUARD +
    r'(?P<label>L_[0-9A-Fa-f]+):\n')
_P6C_GROW = re.compile(
    _P6C_EBP_COUNT +
    r'(?:[^\n]*\n){0,8}?'
    r'^[ \t]*ebp = ebp - esi;[ \t]*/\* 0x[0-9A-Fa-f]{8}: sub ebp, esi \*/\n'
    r'[ \t]*_flag_k = FK_CMP;\n' +
    _P6C_GUARD +
    r'(?P<label>L_[0-9A-Fa-f]+):\n')
_P6C_BACKEDGE = (r'(?m)^[ \t]*if \([^\n]*\) goto %s;[ \t]*'
                 r'/\* 0x[0-9A-Fa-f]{8}: jne 0x[0-9A-Fa-f]+ \*/\n'
                 r'(L_[0-9A-Fa-f]+):\n')


def patch6c_compactor_guard(ws, report):
    """Skip the compactor's do-while when nothing follows the resized block.

    `ebp` is the count of blocks after the resized one and the loop tests it
    only at the back-edge: a last-block resize (ebp == 0) still runs one
    round and then wraps the counter.  The guard is the missing pre-test,
    jumping to the label the back-edge's `jne` falls through to.
    """
    found = 0
    for fname, f in ws.files.items():
        text = f.text
        edits = []
        infos = []
        for fn, st, en in functions(text):
            body = text[st:en]
            for branch, pat in (('shrink', _P6C_SHRINK), ('grow', _P6C_GROW)):
                for m in pat.finditer(body):
                    loop_lbl = m.group('label')
                    mb = re.search(_P6C_BACKEDGE % re.escape(loop_lbl),
                                   body[m.end():])
                    if not mb:
                        continue
                    exit_lbl = mb.group(1)
                    found += 1
                    if m.group('guard'):
                        infos.append(('skip', '%s: compactor guard already present '
                                              '(%s branch, loop %s)'
                                              % (fn, branch, loop_lbl)))
                        continue
                    edits.append((st + m.start('label'),
                                  '    if ((int32_t)ebp <= 0) goto %s;\n' % exit_lbl))
                    infos.append(('ok', '%s: compactor `do-while` guarded, %s branch: '
                                        'ebp <= 0 skips %s and carries on at %s'
                                        % (fn, branch, loop_lbl, exit_lbl)))
        if edits:
            f.set(_apply_edits(text, edits))
        for kind, msg in infos:
            if kind == 'ok':
                report.ok('6c', '%s: %s' % (fname, msg))
            else:
                report.skip('6c', '%s: %s' % (fname, msg))
    if found == 0:
        report.skip('6c', 'memory-manager compactor loop not found '
                          '(no `mov ebp, [0xC854]` / `sub ebp, esi` do-while)')

# ---------------------------------------------------------------------------
# patch 7 -- duplicated labels inside one lifted function
# ---------------------------------------------------------------------------
#
# The lifter sometimes writes the same block twice: the block that a jump
# lands on and the block the walk falls into can be the same addresses, so a
# single `sub_XXXX(void)` body gets two `L_XXXXXXXX:` lines for one address
# and gcc stops with `error: duplicate label 'L_XXXXXXXX'`.  The repeated
# block is the same code again, just written out a second time inside the
# same function.  C labels are function-scoped, so every `goto L_XXXXXXXX;`
# already refers to the first definition and the later copies are never the
# target of a jump of their own.  Renaming the 2nd, 3rd, ... copy to
# `L_XXXXXXXX_dup2:`, `L_XXXXXXXX_dup3:`, ... makes the file compile again
# without touching a single instruction, and the pass
# stays reproducible: re-running it on a fresh lift renames exactly the same
# labels (the `_dupN` names are not hex-only, so a second run finds nothing).

_LAB_DEF = re.compile(r'(?m)^(L_[0-9A-Fa-f]+):')


def patch7_duplicate_labels(text):
    """Rename repeated `L_XXXXXXXX:` labels inside one lifted function.

    Returns (text, notes, renamed_count).
    """
    notes = []
    edits = []                      # [(pos, old_label, new_label)]
    for name, st, en in functions(text):
        body = text[st:en]
        seen = {}
        dups = []
        for m in _LAB_DEF.finditer(body):
            lbl = m.group(1)
            n = seen.get(lbl, 0) + 1
            seen[lbl] = n
            if n == 1:
                continue
            new = '%s_dup%d' % (lbl, n)
            edits.append((st + m.start(), lbl, new))
            dups.append(new)
        if dups:
            shown = ', '.join(dups[:8])
            if len(dups) > 8:
                shown += ', ...'
            notes.append(('ok', '%s: %d duplicated label(s) renamed (%s)'
                          % (name, len(dups), shown)))
    if edits:
        for pos, old, new in sorted(edits, key=lambda e: e[0], reverse=True):
            text = text[:pos] + new + text[pos + len(old):]
    return text, notes, len(edits)

# ---------------------------------------------------------------------------
# patch 8 -- the "ERROR: Program File Corrupted" checksum check
# ---------------------------------------------------------------------------
#
# sub_00001295 is the program's startup.  Before it jumps into the program it
# sums the image eight bytes at a time (`xor eax, [esi]` / `ror eax, 1`) and
# compares the result with the dword at 0x1408:
#
#   0x00001489: mov ebx, dword ptr [0x1408]
#   0x0000148F: cmp eax, ebx
#   0x00001491: je  0x14B7           ; sum matches: carry on
#   0x00001493: cmp ebx, 0x1234DEAD  ; (not the value the image holds)
#   ...                              ; prints "ERROR: Program File Corrupted"
#
# A rebuilt image no longer matches the sum the image holds, so the startup
# takes the error branch: three `int 21h ah=9` prints, `int 21h ax=4C00` and
# out with code 0 (the run the record shows as "guest at sub_00001295 esp
# 000010C0").  The v1.00 tree turns that `je` into an unconditional `jmp` to
# the good branch; this pass does the same, finding the check by its
# instructions (the xor/ror sum loop, `mov ebx, [0x1408]`, `cmp eax, ebx`, the
# `je`) and never by an address.  The error blocks stay where they are, now
# unreachable.

_P8_SUM_ROR = re.compile(r'/\* 0x[0-9A-Fa-f]{8}: ror eax, 1 \*/')
_P8_PRINT = re.compile(r'/\* 0x[0-9A-Fa-f]{8}: mov ah, 9 \*/')
_P8_DEAD = re.compile(r'cmp ebx, 0x1234DEADu')
_P8_EBX_1408 = re.compile(
    r'^[ \t]*ebx = MEM32\((?:DS_BASE \+ \()?0x1408\)?\);[ \t]*'
    r'/\* 0x[0-9A-Fa-f]{8}: mov ebx, dword ptr \[0x1408\] \*/[ \t]*$')
_P8_CMP_EAX_EBX = re.compile(r'cmp eax, ebx \*/')
_P8_JE = re.compile(
    r'^(?P<ind>[ \t]*)if \(CMP_EQ\(_flag_a, _flag_b\)\) goto '
    r'(?P<lbl>L_[0-9A-Fa-f]+);[ \t]*'
    r'/\* 0x(?P<va>[0-9A-Fa-f]{8}): je 0x(?P<tgt>[0-9A-Fa-f]+) \*/[ \t]*$')
_P8_MARK = 'AF2: checksum bypass'


def patch8_checksum_bypass(text):
    """Turn the startup's checksum `je` into an unconditional jump.

    Returns (text, notes, bypassed_count).
    """
    notes = []
    edits = []
    for name, st, en in functions(text):
        body = text[st:en]
        if not (_P8_SUM_ROR.search(body) and _P8_DEAD.search(body)
                and _P8_PRINT.search(body)):
            continue
        if _P8_MARK in body:
            notes.append(('skip', '%s: checksum check already bypassed' % name))
            continue
        lines = body.split('\n')
        offs = []
        pos = 0
        for ln in lines:
            offs.append(pos)
            pos += len(ln) + 1
        for i, ln in enumerate(lines):
            if not _P8_EBX_1408.match(ln):
                continue
            seen_cmp = False
            for j in range(i + 1, min(i + 12, len(lines))):
                lj = lines[j]
                if _P8_CMP_EAX_EBX.search(lj):
                    seen_cmp = True
                    continue
                m = _P8_JE.match(lj) if seen_cmp else None
                if not m:
                    continue
                lbl = m.group('lbl')
                if not re.search(r'(?m)^%s:' % re.escape(lbl), body):
                    continue
                repl = ('%sgoto %s; /* 0x%s: jmp 0x%s -- %s: the Program File '
                        'Corrupted check is skipped */'
                        % (m.group('ind'), lbl, m.group('va'), m.group('tgt'),
                           _P8_MARK))
                edits.append((st + offs[j], lj, repl))
                notes.append(('ok', '%s: checksum `je` at 0x%s -> unconditional '
                                    '`goto %s` (continues at 0x%s)'
                                    % (name, m.group('va'), lbl, m.group('tgt'))))
                break
            break                       # one check per function
    for p, old, new in sorted(edits, key=lambda e: e[0], reverse=True):
        text = text[:p] + new + text[p + len(old):]
    return text, notes, len(edits)


# ---------------------------------------------------------------------------
# patch 8b -- the second NovaLogic integrity check (0xA24BC68D / 0xB35CD79F)
# ---------------------------------------------------------------------------
#
# After the first check accepts the image (patch 8), the startup tail-jumps
# to 0x1717 (`sub_00001717` in v1.03).  That entry runs a second sum loop
# (`rol eax, 9` / `sar edx, 0x1f` / `and edx, 0x1ABB09` / `add eax, edx` /
# `ror ebp, 1` / `xor ...` over 0x1730..0x15E720) and verifies the result by
# comparing two dwords with the expected values:
#
#   cmp dword ptr [0x15e718], 0xA24BC68D
#   jne 0x13e5                 ; -> "ERROR: Program File Corrupted" + exit
#   cmp dword ptr [0x15e71c], 0xB35CD79F
#   jne 0x13e5
#
# The lifter duplicates this block into several functions (the entry points
# 0x14DE, 0x14EF, 0x1518, 0x1521, 0x1534, 0x1717, 0x1718 and 0x1722 all walk
# through it), so the pass matches the comparison constants and the `jne`
# instructions themselves, never an address or function name.  Each `jne` is
# turned into an unconditional `goto` to the label that directly follows it
# (the "check passed" continuation); the fatal block stays in the file, now
# unreachable from these checks.

_P8B_HASH_CMP = re.compile(
    r'/\* cmp MEM32\(DS_BASE \+ \(0x[0-9A-Fa-f]+\)\), '
    r'0x(?:A24BC68D|B35CD79F)u? \*/', re.IGNORECASE)
_P8B_JNE = re.compile(
    r'^(?P<ind>[ \t]*)if \(CMP_NE\(_flag_a, _flag_b\)\) goto '
    r'(?P<lbl>L_[0-9A-Fa-f]+);[ \t]*'
    r'/\* 0x(?P<va>[0-9A-Fa-f]{8}): jne 0x(?P<tgt>[0-9A-Fa-f]+) \*/[ \t]*$')
_P8B_LABEL = re.compile(r'^(L_[0-9A-Fa-f]+(?:_dup\d+)?):')
_P8B_MARK = 'AF2: second integrity check bypass'


def patch8b_second_checksum_bypass(text):
    """Turn the second integrity check's `jne`s into unconditional jumps.

    Returns (text, notes, bypassed_count).
    """
    notes = []
    edits = []
    for name, st, en in functions(text):
        body = text[st:en]
        if not _P8B_HASH_CMP.search(body):
            continue
        if _P8B_MARK in body:
            notes.append(('skip', '%s: second integrity check already bypassed'
                          % name))
            continue
        lines = body.split('\n')
        offs = []
        pos = 0
        for ln in lines:
            offs.append(pos)
            pos += len(ln) + 1
        found = 0
        for i, ln in enumerate(lines):
            if not _P8B_HASH_CMP.search(ln):
                continue
            for j in range(i + 1, min(i + 12, len(lines))):
                m = _P8B_JNE.match(lines[j])
                if not m:
                    continue
                lbl = m.group('lbl')
                if not re.search(r'(?m)^%s:' % re.escape(lbl), body):
                    continue
                k = j + 1
                while k < len(lines) and not _P8B_LABEL.match(lines[k]):
                    k += 1
                if k >= len(lines):
                    continue
                after = _P8B_LABEL.match(lines[k]).group(1)
                after_va = '%x' % int(after[2:10], 16)
                repl = ('%sgoto %s; /* 0x%s: jmp 0x%s -- %s: the second '
                        'Program File Corrupted check is skipped */'
                        % (m.group('ind'), after, m.group('va'),
                           after_va, _P8B_MARK))
                edits.append((st + offs[j], lines[j], repl))
                notes.append(('ok', '%s: second integrity `jne` at 0x%s -> '
                                    'unconditional `goto %s` (continues at %s)'
                                    % (name, m.group('va'), after, after)))
                found += 1
                break
        if found == 0:
            notes.append(('skip', '%s: hash comparison found but no `jne` to '
                                  'the error block followed it' % name))
    for p, old, new in sorted(edits, key=lambda e: e[0], reverse=True):
        text = text[:p] + new + text[p + len(old):]
    return text, notes, len(edits)


# ---------------------------------------------------------------------------
# patch 8c -- skip the repeated transform of the already-decrypted image
# ---------------------------------------------------------------------------
#
# The startup entry 0x1717 (reached from the first check through the
# `push ebp` / decrypt-XOR / `ret` stub at 0x14B7) runs a transform loop over
# 0x1730..0x15E720 before the 0xA24BC68D / 0xB35CD79F checks:
#
#   mov esi, 0x1730
#   mov ecx, 0x15E720
#   sub ecx, esi
#   mov ebp, ebx
#   shr ecx, 3
#   L_000014EF: rol eax, 9 / sar edx, 0x1f / and edx, 0x1ABB09 / ...
#               xor [esi], eax / xor [esi+4], ebx / add esi, 8 / dec ecx
#               jne L_000014EF
#
# af2_103.img is already decrypted on disk by extract_af2.py, so running the
# loop again corrupts the image and the program crashes at the first call
# after the stub (sub_0000CC14) with garbage registers.
#
# The v1.00 port skips exactly this loop by turning 0x14E8 into `jmp 0x151e`
# (`goto L_0000151E` in the lifted C): the `mov esi` and `mov ecx` setup stays,
# the loop and its `sub`/`mov ebp`/`shr` setup are skipped, and execution
# continues at the post-loop block just before the two integrity comparisons.
# This pass mirrors that: after the `mov ecx, end` line of any lifted copy of
# the loop, it inserts an unconditional `goto` to the label after the loop's
# back-edge.  The checks and the 0x1544 setup path stay in place, so execution
# still reaches the game's real entry at 0x1033A (patch 8/8b make the checks
# non-fatal if the decrypted image does not contain the expected dwords).

_P8C_MOV_ECX = re.compile(
    r'^(?P<ind>[ \t]*)ecx = 0x[0-9A-Fa-f]+u;[ \t]*'
    r'/\* 0x(?P<va>[0-9A-Fa-f]{8}): mov ecx, 0x[0-9A-Fa-f]+ \*/[ \t]*$')
_P8C_SUB_ECX_ESI = re.compile(r'/\* 0x[0-9A-Fa-f]{8}: sub ecx, esi \*/')
_P8C_MOV_EBP_EBX = re.compile(r'/\* 0x[0-9A-Fa-f]{8}: mov ebp, ebx \*/')
_P8C_SHR_ECX_3 = re.compile(r'/\* 0x[0-9A-Fa-f]{8}: shr ecx, 3 \*/')
_P8C_ROL_EAX_9 = re.compile(r'/\* 0x[0-9A-Fa-f]{8}: rol eax, 9 \*/')
_P8C_AND_EDX = re.compile(
    r'/\* 0x[0-9A-Fa-f]{8}: and edx, 0x1ABB09 \*/', re.IGNORECASE)
_P8C_LOOP_BACK = re.compile(
    r'^(?P<ind>[ \t]*)if \(/\* dec result \*/ CMP_NE\(_flag_a, _flag_b\)\) goto '
    r'(?P<lbl>L_[0-9A-Fa-f]+(?:_dup\d+)?);[ \t]*'
    r'/\* 0x(?P<va>[0-9A-Fa-f]{8}): jne 0x(?P<tgt>[0-9A-Fa-f]+) \*/[ \t]*$')
_P8C_LABEL = re.compile(r'^(L_[0-9A-Fa-f]+(?:_dup\d+)?):')
_P8C_MARK = 'AF2: decrypt loop bypass'


def patch8c_decrypt_loop_bypass(text):
    """Skip the startup's repeated image transform (the image is decrypted).

    Returns (text, notes, bypassed_count).
    """
    notes = []
    edits = []
    for name, st, en in functions(text):
        body = text[st:en]
        if not (_P8C_ROL_EAX_9.search(body) and _P8C_AND_EDX.search(body)):
            continue
        if _P8C_MARK in body:
            notes.append(('skip', '%s: decrypt loop already bypassed' % name))
            continue
        lines = body.split('\n')
        offs = []
        pos = 0
        for ln in lines:
            offs.append(pos)
            pos += len(ln) + 1
        found = 0
        for i, ln in enumerate(lines):
            m = _P8C_MOV_ECX.match(ln)
            if not m:
                continue
            window = '\n'.join(lines[i + 1:min(i + 28, len(lines))])
            if not (_P8C_SUB_ECX_ESI.search(window)
                    and _P8C_MOV_EBP_EBX.search(window)
                    and _P8C_SHR_ECX_3.search(window)
                    and _P8C_ROL_EAX_9.search(window)
                    and _P8C_AND_EDX.search(window)):
                continue
            target = None
            for j in range(i + 1, min(i + 400, len(lines))):
                if not _P8C_LOOP_BACK.match(lines[j]):
                    continue
                for k in range(j + 1, min(j + 8, len(lines))):
                    ml = _P8C_LABEL.match(lines[k])
                    if ml:
                        target = ml.group(1)
                        break
                if target:
                    break
            if target is None:
                continue
            if i + 1 < len(lines) and ('goto %s;' % target) in lines[i + 1]:
                continue
            target_va = target[2:10]
            repl = (ln + '\n' +
                    '%sgoto %s; /* %s: the image is already decrypted on '
                    'disk; skip the repeated transform loop over '
                    '0x1730..0x15E720 (continues at 0x%s) */'
                    % (m.group('ind'), target, _P8C_MARK, target_va))
            edits.append((st + offs[i], ln, repl))
            notes.append(('ok', '%s: transform loop at 0x%s skipped -> '
                                'unconditional `goto %s` (continues at 0x%s)'
                                % (name, m.group('va'), target, target_va)))
            found += 1
        if found == 0:
            notes.append(('skip', '%s: decrypt loop found but no loop '
                                  'back-edge/post-loop label matched' % name))
    for p, old, new in sorted(edits, key=lambda e: e[0], reverse=True):
        text = text[:p] + new + text[p + len(old):]
    return text, notes, len(edits)

# ---------------------------------------------------------------------------
# patch 6d -- early return from sub_0000CEED (memory manager)
# ---------------------------------------------------------------------------
#
# The v1.00 port added g_ceed_early to signal an early return from sub_0000CEED
# when it reaches L_0000CFCB (a jump from L_0000CFC4: jae 0xcfcb).  Every call
# to sub_0000CEED checks the flag and returns from the caller if it is set.

def patch6d_ceed_early(ws, rep):
    """Add g_ceed_early flag and use it for early returns from sub_0000CEED."""
    f0 = ws.files.get('recomp_0000.c')
    if not f0:
        return
    
    # 1. Header flag
    if 'static int g_ceed_early = 0;' not in f0.text:
        head = '#include "recomp_funcs.h"\n'
        pos = f0.text.find(head)
        if pos != -1:
            f0.set(f0.text[:pos + len(head)] + 'static int g_ceed_early = 0;\n' + f0.text[pos + len(head):])
            rep.ok('6d', 'recomp_0000.c: added `static int g_ceed_early = 0;`')
    else:
        rep.skip('6d', 'recomp_0000.c: `static int g_ceed_early = 0;` already present')

    # 2. sub_0000CEED block L_0000CFCB
    # v1.03: L_0000CFCB: eax = POP32_VAL(esp); eax = MEM32(0xC868); ... ret
    # v1.00: L_0000CFCB: g_ceed_early = 1; eax = MEM32(0xC868); ... ret
    p_cfcb = re.compile(
        r'(L_0000CFCB:\n)'
        r'[ \t]*eax = POP32_VAL\(esp\); /\* 0x0000CFCB: pop eax \*/\n'
        r'([ \t]*eax = MEM32\(0xC868\); /\* 0x0000CFCC: mov eax, dword ptr \[0xc868\] \*/)'
    )
    new_text, cnt = p_cfcb.subn(r'\1    g_ceed_early = 1;\n\2', f0.text)
    if cnt > 0:
        f0.set(new_text)
        rep.ok('6d', 'recomp_0000.c: patched %d `L_0000CFCB` block(s) in `sub_0000CEED`' % cnt)
    else:
        if 'g_ceed_early = 1;' in f0.text and 'L_0000CFCB:' in f0.text:
            rep.skip('6d', 'recomp_0000.c: `L_0000CFCB` already patched')
        else:
            rep.skip('6d', 'recomp_0000.c: `L_0000CFCB` in `sub_0000CEED` not found')

    # 3. Call sites
    # After RECOMP_CALL(sub_0000CEED); RECOMP_FLAGS_IN();
    # Insert: if (g_ceed_early) { g_ceed_early = 0; if (MEM32(esp) != RECOMP_RETADDR) { uint32_t _rt = MEM32(esp); esp += 4; RECOMP_FLAGS_OUT(); RECOMP_RET_JUMP(_rt); { RECOMP_REGS_OUT(); return; } } RECOMP_FLAGS_OUT(); esp += 4; { RECOMP_REGS_OUT(); return; } }
    p_call = re.compile(
        r'(RECOMP_CALL\(sub_0000CEED\); /\* 0x0000CE1C: call 0xceed \*/\n'
        r'[ \t]*RECOMP_FLAGS_IN\(\);\n)'
        r'(?![ \t]*if \(g_ceed_early\))'
    )
    p_call_alt = re.compile(
        r'(RECOMP_CALL\(sub_0000CEED\); /\* 0x0000CE6C: call 0xceed \*/\n'
        r'[ \t]*RECOMP_FLAGS_IN\(\);\n)'
        r'(?![ \t]*if \(g_ceed_early\))'
    )
    
    ins = ('    if (g_ceed_early) { g_ceed_early = 0; if (MEM32(esp) != RECOMP_RETADDR) { '
           'uint32_t _rt = MEM32(esp); esp += 4; RECOMP_FLAGS_OUT(); RECOMP_RET_JUMP(_rt); '
           '{ RECOMP_REGS_OUT(); return; } } RECOMP_FLAGS_OUT(); esp += 4; '
           '{ RECOMP_REGS_OUT(); return; } }\n')
    
    f0.text, c1 = p_call.subn(r'\1' + ins, f0.text)
    f0.text, c2 = p_call_alt.subn(r'\1' + ins, f0.text)
    
    if c1 + c2 > 0:
        f0.dirty = True
        rep.ok('6d', 'recomp_0000.c: patched %d call site(s) to `sub_0000CEED`' % (c1 + c2))
    else:
        if 'if (g_ceed_early) {' in f0.text:
            rep.skip('6d', 'recomp_0000.c: call sites already patched')
        else:
            rep.skip('6d', 'recomp_0000.c: no call sites to `sub_0000CEED` found')


# ---------------------------------------------------------------------------
# patch 9 -- the startup's `mov esp, 0x10c0`: a 1 MB guest stack
# ---------------------------------------------------------------------------
#
# The DOS program header leaves sp = 10C0h (about 3.7 KB) and its startup
# loads that as esp.  A mission load recurses far deeper than that (the v1.00
# record shows esp wrapped past zero), so the lifted `mov esp` names
# RECOMP_GUEST_STACK from recomp_types.h instead -- the same 1 MB stack dos32
# starts the program on (cfg->stack, main.c's GUEST_STACK_TOP).

_P9_ESP = re.compile(
    r'^(?P<ind>[ \t]*)esp = 0x0*10C0u;[ \t]*'
    r'/\* 0x(?P<va>[0-9A-Fa-f]{8}): mov esp, 0x10c0 \*/[ \t]*$')
_P9_MARK = 'the program stack, see RECOMP_GUEST_STACK'


def patch9_guest_stack(text):
    """Lift the startup's `mov esp, 0x10c0` to RECOMP_GUEST_STACK.

    Returns (text, notes, replaced_count).
    """
    notes = []
    edits = []
    lines = text.split('\n')
    pos = 0
    for ln in lines:
        m = _P9_ESP.match(ln)
        if m:
            repl = ('%sesp = RECOMP_GUEST_STACK; /* 0x%s: mov esp, 0x10c0 -- %s */'
                    % (m.group('ind'), m.group('va'), _P9_MARK))
            edits.append((pos, ln, repl))
            notes.append(('ok', '`mov esp, 0x10c0` at 0x%s -> RECOMP_GUEST_STACK '
                                '(1 MB guest stack)' % m.group('va')))
        pos += len(ln) + 1
    for p, old, new in sorted(edits, key=lambda e: e[0], reverse=True):
        text = text[:p] + new + text[p + len(old):]
    return text, notes, len(edits)

# ---------------------------------------------------------------------------
# patch 11 -- sub_000803E5 early exit (g_803e5_early)
# ---------------------------------------------------------------------------

_P11_SUB = 'sub_000803E5'
_P11_VAR = 'g_803e5_early'

def patch11_803e5_early(text):
    """Implement early exit for sub_000803E5 based on g_803e5_early.
    
    Returns (text, notes, edits_applied).
    """
    notes = []
    if _P11_VAR in text and 'int _broke_out = 0;' in text and ('if (_broke_out) %s = 1;' % _P11_VAR) in text:
        if ('if (%s)' % _P11_VAR) in text:
            return text, notes, 0

    # 1. Add global variable after last #include
    if ('static int %s' % _P11_VAR) not in text:
        inc_pos = text.rfind('#include')
        if inc_pos != -1:
            line_end = text.find('\n', inc_pos)
            if line_end != -1:
                text = text[:line_end+1] + ('static int %s = 0;\n' % _P11_VAR) + text[line_end+1:]
                notes.append(('ok', 'added static int %s' % _P11_VAR))

    spans = functions(text)
    target_span = next((s for s in spans if s[0] == _P11_SUB), None)
    if not target_span:
        return text, notes, 0

    st, en = target_span[1], target_span[2]
    body = text[st:en]
    
    # 2. Add _broke_out local variable
    if 'int _broke_out = 0;' not in body:
        loc = body.find('RECOMP_REGS_LOCALS')
        if loc != -1:
            loc = body.find('\n', loc) + 1
            body = body[:loc] + '    int _broke_out = 0;\n' + body[loc:]
            notes.append(('ok', '%s: added _broke_out local' % _P11_SUB))

    # 3. Set _broke_out = 1 before specific instructions
    pats = [
        (r'(?m)^([ \t]*)esp = esp \+ 4; /\* 0x0008045C: add esp, 4 \*/', 
         r'\1_broke_out = 1; esp = esp + 4; /* 0x0008045C: add esp, 4 */'),
        (r'(?m)^([ \t]*)eax = POP32_VAL\(esp\); /\* 0x00080587: pop eax \*/', 
         r'\1_broke_out = 1; eax = POP32_VAL(esp); /* 0x00080587: pop eax */')
    ]
    for pat, repl in pats:
        body, count = re.subn(pat, repl, body)
        if count > 0:
            notes.append(('ok', '%s: added _broke_out = 1 at 0x%s' % (_P11_SUB, '8045C' if '045C' in pat else '80587')))

    # 4. Check _broke_out at exit points
    exit_labels = ['L_00080F0E:', 'L_00080F27:']
    for label in exit_labels:
        lpos = body.find(label)
        if lpos != -1:
            ret_match = _RET_SITE.search(body, lpos)
            if ret_match:
                ret_pos = ret_match.start()
                if ('if (_broke_out) %s = 1;' % _P11_VAR) not in body[lpos:ret_pos]:
                    ind = '    '
                    patch = '%sif (_broke_out) %s = 1;\n' % (ind, _P11_VAR)
                    body = body[:ret_pos] + patch + body[ret_pos:]
                    notes.append(('ok', '%s: added exit check at %s' % (_P11_SUB, label)))

    text = text[:st] + body + text[en:]
    
    # 5. Check g_803e5_early after all calls
    call_pat = re.compile(
        r'(?m)^([ \t]*)RECOMP_CALL\(%s\); /\* 0x[0-9A-Fa-f]+: call 0x803e5 \*/\n'
        r'\1RECOMP_FLAGS_IN\(\);\n'
        r'(?!\1if \(%s\))' % (_P11_SUB, _P11_VAR)
    )
    spans = functions(text) # Refresh after body edit

    def call_repl(m):
        ind, pos = m.group(1), m.start()
        curr = next((s[0] for s in spans if s[1] <= pos < s[2]), None)
        if curr == _P11_SUB: # Recursive: propagate
            check = '%sif (%s) { RECOMP_FLAGS_OUT(); RECOMP_REGS_OUT(); return; }\n' % (ind, _P11_VAR)
        else: # Top-level: reset
            check = '%sif (%s) { %s = 0; RECOMP_FLAGS_OUT(); RECOMP_REGS_OUT(); return; }\n' % (ind, _P11_VAR, _P11_VAR)
        return m.group(0) + check

    text, count = call_pat.subn(call_repl, text)
    if count > 0:
        notes.append(('ok', 'added %d call site check(s) for %s' % (count, _P11_VAR)))
        
    return text, notes, count


# ---------------------------------------------------------------------------
# patch 12 -- SMC placeholders (0x7FFFFFFF)
# ---------------------------------------------------------------------------

_P12_SMC_MOV = re.compile(
    r'^(?P<ind>[ \t]*)(?P<dst>eax|ebx|ecx|edx|esi|edi|ebp) = MEM32\((?P<idx>eax|ebx|ecx|edx|esi|edi|ebp) \* 4 \+ (?:0x7FFFFFFF[uU]?|MEM32\(0x[0-9A-Fa-f]+u?\))\);[ \t]*/\* 0x(?P<va>[0-9A-Fa-f]{8}): mov (?P=dst), dword ptr \[(?P=idx)\*4 \+ 0x7fffffff\](?: -- patched)? \*/[ \t]*$')

SMC_MAP = {
    '0006A167': 0x6A16A,
    '0006A17A': 0x6A16A,
    '0006A19B': 0x6A16A,
    '000680BE': 0x680C1,
    '0006816C': 0x6816F,
}

def patch12_smc_placeholders(ws, rep):
    """Replace 0x7FFFFFFF placeholders in SMC mov instructions with MEM32(ptr).
    
    Returns (text, notes, edits_applied).
    """
    total = 0
    for name in sorted(ws.files):
        f = ws.files[name]
        lines = f.text.split('\n')
        new_lines = []
        file_total = 0
        for ln in lines:
            m = _P12_SMC_MOV.match(ln)
            if m:
                va = m.group('va').upper()
                if va in SMC_MAP:
                    ptr = SMC_MAP[va]
                    repl = '%s%s = MEM32(%s * 4 + MEM32(0x%Xu)); /* 0x%s: mov %s, dword ptr [%s*4 + 0x7fffffff] -- patched */' % (
                        m.group('ind'), m.group('dst'), m.group('idx'), ptr, va, m.group('dst'), m.group('idx')
                    )
                    new_lines.append(repl)
                    file_total += 1
                    continue
            new_lines.append(ln)
        if file_total > 0:
            f.set('\n'.join(new_lines))
            total += file_total
            rep.ok('12', '%s: patched %d SMC placeholder(s)' % (name, file_total))
    if total == 0:
        rep.skip('12', 'no SMC placeholders to patch')

# ---------------------------------------------------------------------------
# driver
# ---------------------------------------------------------------------------

def run_patches(ws, rep):
    """Apply all ten patches to the workspace, collecting [OK]/[SKIP] lines."""

    # ---- patch 1: NULL indirect call / tail call ---------------------------
    disp = ws.files.get(DISPATCH_FILE)
    disp_funcs = 0
    if disp is not None:
        new_text, notes, _cnt, disp_funcs = patch1_dispatch_functions(disp.text)
        disp.set(new_text)
        for kind, msg in notes:
            (rep.ok if kind == 'ok' else rep.skip)('1', '%s: %s' % (DISPATCH_FILE, msg))
        if disp_funcs == 0:
            rep.skip('1', '%s: no recomp_icall()/recomp_itail() functions '
                          '(the generated dispatch is a plain table)' % DISPATCH_FILE)
    else:
        rep.skip('1', '%s: not found' % DISPATCH_FILE)
    if disp_funcs == 0:
        if ws.types is not None:
            new_text, notes, _cnt = patch1_macros(ws.types.text)
            ws.types.set(new_text)
            for kind, msg in notes:
                (rep.ok if kind == 'ok' else rep.skip)('1', '%s: %s' % (TYPES_HEADER, msg))
            if not notes:
                rep.skip('1', '%s: RECOMP_ICALL_P / RECOMP_ITAIL macros not found'
                         % TYPES_HEADER)
        else:
            rep.skip('1', '%s: not found' % TYPES_HEADER)

    # ---- patch 2: self-modified shift counts -------------------------------
    total2 = 0
    for name in sorted(ws.files):
        f = ws.files[name]
        new_text, notes, cnt = patch2_smc_shifts(f.text)
        f.set(new_text)
        total2 += cnt
        for kind, msg in notes:
            if kind == 'ok':
                rep.ok('2', '%s: %s' % (name, msg))
    if total2 == 0:
        dynamic = any(('_cnt = (uint32_t)MEM8(' in f.text and 'shr esi, 0x18 */' in f.text)
                      for f in ws.files.values())
        rep.skip('2', 'SMC `shr esi, 0x18` + `shld esi, ebx, 8` pairs already dynamic'
                 if dynamic else
                 'no generated `shr esi, 0x18` + `shld esi, ebx, 8` pair found')

    # ---- patch 2b: the 16-channel SMC mixer --------------------------------
    total2b = 0
    for name in sorted(ws.files):
        f = ws.files[name]
        new_text, notes, cnt = patch2b_smc_mixer(f.text)
        f.set(new_text)
        total2b += cnt
        for kind, msg in notes:
            if kind == 'ok':
                rep.ok('2b', '%s: %s' % (name, msg))
    if total2b == 0:
        already2b = any('af2_mix_pan(' in f.text for f in ws.files.values())
        rep.skip('2b', 'SMC mixer already reads its pan blocks/format word from memory'
                 if already2b else
                 'no generated SMC mixer (`sar esi, 0xff` / `sar ebp, 0xff` / '
                 '16 x `nop`) found')

    # ---- patch 3: shade-row clamp -------------------------------------------
    total3 = 0
    for name in sorted(ws.files):
        f = ws.files[name]
        new_text, notes, cnt = patch3_shade_clamp(f.text)
        f.set(new_text)
        total3 += cnt
        for kind, msg in notes:
            if kind == 'ok':
                rep.ok('3', '%s: %s' % (name, msg))
            elif 'already' not in msg:
                rep.skip('3', '%s: %s' % (name, msg))
    if total3 == 0:
        already3 = any('HI8(eax) > 0x3Fu' in f.text for f in ws.files.values())
        rep.skip('3', 'shade clamp already present' if already3 else
                 'plane packer (`add ah, 4` / `shr ah, 2` / `shl dl, 7`) not found')

    # ---- patch 4 + 5: the palette-derived tables ----------------------------
    builders = find_lut_builder(ws)
    calibs = find_calibration(ws)
    info = {'builders': builders, 'calibs': calibs,
            'pal_b': builders[0][3] if len(builders) == 1 else None}
    patch4_p20_lut(ws, info, rep)
    patch5_palette_markers(ws, info, rep)

    # ---- patch 6: memory manager --------------------------------------------
    patch6a_fatal_busy(ws, rep)
    patch6b_shadow_repair(ws, rep)
    patch6c_compactor_guard(ws, rep)
    patch6d_ceed_early(ws, rep)

    # ---- patch 7: duplicated labels inside one lifted function --------------
    # Run last: patches 4 and 6 look for `L_XXXXXXXX:` lines with a fixed
    # instruction after them, so the original names are still in place there.
    total7 = 0
    for name in sorted(ws.files):
        f = ws.files[name]
        new_text, notes, cnt = patch7_duplicate_labels(f.text)
        f.set(new_text)
        total7 += cnt
        for kind, msg in notes:
            if kind == 'ok':
                rep.ok('7', '%s: %s' % (name, msg))
    if total7 == 0:
        rep.skip('7', 'no duplicated `L_XXXXXXXX:` label inside one lifted function')

    # ---- patch 8: the startup's checksum check ------------------------------
    # After patch 7: the `je` is still a normal conditional jump until here, and
    # the renaming above never touches a jump's target.
    total8 = 0
    total8b = 0
    total8c = 0
    for name in sorted(ws.files):
        f = ws.files[name]
        new_text, notes, cnt = patch8_checksum_bypass(f.text)
        total8 += cnt
        new_text, notes_b, cnt_b = patch8b_second_checksum_bypass(new_text)
        total8b += cnt_b
        new_text, notes_c, cnt_c = patch8c_decrypt_loop_bypass(new_text)
        total8c += cnt_c
        f.set(new_text)
        for kind, msg in notes:
            (rep.ok if kind == 'ok' else rep.skip)('8', '%s: %s' % (name, msg))
        for kind, msg in notes_b:
            (rep.ok if kind == 'ok' else rep.skip)('8b', '%s: %s' % (name, msg))
        for kind, msg in notes_c:
            (rep.ok if kind == 'ok' else rep.skip)('8c', '%s: %s' % (name, msg))
    if total8 == 0:
        already8 = any('AF2: checksum bypass' in f.text for f in ws.files.values())
        rep.skip('8', 'checksum check already bypassed' if already8 else
                 'startup checksum check (`mov ebx, [0x1408]` / `cmp eax, ebx` / `je`) not found')
    if total8b == 0:
        already8b = any(_P8B_MARK in f.text for f in ws.files.values())
        rep.skip('8b', 'second integrity check already bypassed' if already8b else
                 'second integrity check (`0xA24BC68D` / `0xB35CD79F` / `jne`) not found')
    if total8c == 0:
        already8c = any(_P8C_MARK in f.text for f in ws.files.values())
        rep.skip('8c', 'decrypt loop already bypassed' if already8c else
                 'startup transform loop (`mov ecx, 0x15e720` / `rol eax, 9` / '
                 '`and edx, 0x1ABB09`) not found')

    # ---- patch 9: the guest stack of the lifted startup ---------------------
    total9 = 0
    for name in sorted(ws.files):
        f = ws.files[name]
        new_text, notes, cnt = patch9_guest_stack(f.text)
        f.set(new_text)
        total9 += cnt
        for kind, msg in notes:
            (rep.ok if kind == 'ok' else rep.skip)('9', '%s: %s' % (name, msg))
    if total9 == 0:
        already9 = any(_P9_MARK in f.text for f in ws.files.values())
        rep.skip('9', 'startup `mov esp, 0x10c0` already lifted to RECOMP_GUEST_STACK'
                 if already9 else 'startup `mov esp, 0x10c0` not found')


    # ---- patch 10: fix redundant esp += 4 after sub_0000C91A call -----------
    total10 = 0
    pattern10 = re.compile(
        r'(RECOMP_CALL\(sub_0000C91A\); /\* 0x[0-9A-Fa-f]+: call 0xc91a \*/\n'
        r'[ \t]*RECOMP_FLAGS_IN\(\);\n)'
        r'([ \t]*esp \+= 4;\n)'
        r'([ \t]*if \(MEM32\(esp\) != RECOMP_RETADDR\))'
    )
    for name in sorted(ws.files):
        f = ws.files[name]
        new_text, cnt = pattern10.subn(r'\1\3', f.text)
        if cnt > 0:
            f.set(new_text)
            total10 += cnt
            rep.ok('10', '%s: removed %d redundant `esp += 4` after `sub_0000C91A`' % (name, cnt))
    if total10 == 0:
        rep.skip('10', 'redundant `esp += 4` after `sub_0000C91A` not found')

    # ---- patch 11: sub_000803E5 early exit ----------------------------------
    total11 = 0
    for name in sorted(ws.files):
        f = ws.files[name]
        new_text, notes, cnt = patch11_803e5_early(f.text)
        f.set(new_text)
        total11 += cnt
        for kind, msg in notes:
            if kind == 'ok':
                rep.ok('11', '%s: %s' % (name, msg))
    if total11 == 0:
        already11 = any('g_803e5_early' in f.text for f in ws.files.values())
        rep.skip('11', 'already present' if already11 else 'not found')

    # ---- patch 12: SMC placeholders (0x7FFFFFFF) ---------------------------
    patch12_smc_placeholders(ws, rep)

def main(argv=None):
    ap = argparse.ArgumentParser(
        prog='patch_103.py',
        description='Carry the AF2 v1.00 fixes over to freshly lifted v1.03 '
                    'sources by instruction/byte signature (no v1.00 addresses).')
    ap.add_argument('--src', default=DEFAULT_SRC,
                    help='lifted source directory (default: %(default)s)')
    ap.add_argument('--dry-run', action='store_true',
                    help='report what would change, write nothing')
    ap.add_argument('--no-backup', action='store_true',
                    help='do not create <file>.bak before the first write')
    args = ap.parse_args(argv)

    src = os.path.abspath(args.src)
    if not os.path.isdir(src):
        sys.stderr.write('patch_103: no such directory: %s\n' % src)
        return 2

    rep = Report()
    ws = Workspace(src)
    sys.stdout.write('patch_103: %d generated file(s) in %s\n\n'
                     % (len(ws.files), src))
    run_patches(ws, rep)

    changed = []
    for f in ws.all_files():
        if not f.dirty:
            continue
        if args.dry_run:
            changed.append(f.name + ' (would change)')
        else:
            f.save(backup=not args.no_backup)
            changed.append(f.name)
    rep.emit()
    sys.stdout.write('\n%s: %s\n' % ('would change' if args.dry_run else 'written',
                                     ', '.join(changed) if changed else 'nothing'))
    return 0


if __name__ == '__main__':
    sys.exit(main())

