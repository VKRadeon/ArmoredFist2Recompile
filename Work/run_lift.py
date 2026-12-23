import os
import pathlib
import shutil
import sys

sys.path.insert(0, os.path.abspath("pcrecomp-main/tools/lift"))
sys.path.insert(0, os.path.abspath("pcrecomp-main/tools/pe"))
sys.path.insert(0, os.path.abspath("C:/AF2_103_Recompile/tools"))
from drive32 import lift_image
import patch_103

out_dir = "src"
os.makedirs(out_dir, exist_ok=True)
stats, entries = lift_image(
    "af2_103.pe.exe",
    "af2_103.functions.json",
    out_dir,
    seeds=[0x2234c, 0x3e936, 0x3ea1e, 0x3fed2, 0x40088, 0x3f7b3, 0x1295, 0x1717, 0x1af8, 0xd9f0, 0xdd30, 0x1033a, 0x142e7, 0x15713, 0x29a2a, 0x29a4c, 0x29a4d, 0x29a97, 0x29c6a, 0x29ddc, 0x29ddc, 0x2c41b, 0x227ef, 0x273c0, 0x28480, 0x2bcf1, 0x2c43d, 0x23f50, 0x26d8d, 0x27b3b, 0x27cea, 0x27ee3, 0x2b894, 0x2bcb9, 0x2da60, 0x30f79, 0x3dc81, 0x3f54e, 0x6353d, 0x678e7, 0x67fee, 0x6802a, 0x684f3, 0x689fe, 0x68a3a, 0x6f05e, 0x6f227, 0x90cc4, 0xb0163, 0x76253, 0x7629c, 0x762ba, 0x762d8, 0x76301, 0x7633e, 0x76369, 0x76387, 0x763a5, 0x763c3, 0x763e1, 0x7645e, 0x76486, 0x76737, 0x767f3, 0x76833, 0x7684f, 0x7686b, 0x76887, 0x76893, 0x768a3, 0x768d7, 0x768fe, 0x7690b, 0x76923, 0x7693f, 0x7695b, 0x76977, 0x76993, 0x769af, 0x769e3, 0x769e8, 0x76a0a, 0x76a31, 0x76a58, 0x76a7f, 0x76aa6, 0x76acd, 0x76af4, 0x76b1b, 0x76b93, 0x76c0b, 0x76c0f, 0x76c13, 0x76c17, 0x76c1b, 0x76c1f, 0x76c3b, 0x76c57, 0x76c73, 0x76c8f, 0x76cab, 0x76cc7, 0x76ce3, 0x76cff, 0x76d1b, 0x76d37, 0x76d53, 0x76d6f, 0x76d73, 0x76d77, 0x76d93, 0x76daf, 0x76dcb, 0x76dd2, 0x76dff, 0x76e2c, 0x76e3a, 0x76e48, 0x76e6a, 0x76e8c, 0x76ef6, 0x76efd, 0x76f04, 0x76f0b, 0x76f12, 0x76f3f, 0x76f7f, 0x76f9d, 0x76fa1, 0x7784f, 0x77870, 0x77894, 0x778b5, 0x778d7, 0x77906, 0x77935, 0x7799a, 0x779f8, 0x77a4f, 0x77ab4, 0x77b0b, 0x77b66, 0x77b99, 0x77bee, 0x77c06, 0x77c2b, 0x77c5a, 0x77c7f, 0x77c97, 0x77cec, 0x77d45, 0x77d71, 0x77d9d, 0x77db4, 0x77dcb, 0x77de2, 0x77df9, 0x77e10, 0x77e36, 0x77e5c, 0x77e82, 0x7809f, 0x780b0, 0x780ce, 0x78103, 0x78130, 0x7815d, 0x7819f, 0x781ef, 0x7820c, 0x7821d, 0x7822e, 0x7823f, 0x78250, 0x782ca, 0x782db, 0x782f3, 0x782fe, 0x78309, 0x78314, 0x7831f, 0x77ea8, 0x77ece, 0x77ef4, 0x77f1a, 0x77f3e, 0x77f62, 0x77f86, 0x77faa, 0x77fcd, 0x77ff0, 0x78013, 0x78035, 0x78057, 0x78079, 0x7808c, 0x7f850, 0x7f950, 0x7fa2b, 0x7fae0, 0x7fb06, 0x7fb2c, 0x7fb52, 0x7fb53, 0x7fbde, 0x7fc37, 0x7fcee, 0x7fdac, 0x7fdce, 0x7fe22, 0x7fe81, 0x7fe9e, 0x7ffda, 0x7ffed, 0x8006c, 0x80141, 0x801a7, 0x15e68f, 0x15e6af, 0x15e6b9],
    split=500,
    dos=True,
)

with open(os.path.join(out_dir, "recomp_funcs.h"), "w", newline="\n") as f:
    f.write("#pragma once\n#include <stdint.h>\n\n")
    for a in entries:
        f.write(f"void sub_{a:08X}(void);\n")

with open(os.path.join(out_dir, "recomp_dispatch.c"), "w", newline="\n") as f:
    f.write('#include "recomp_types.h"\n#include "recomp_funcs.h"\n\n')
    f.write("const recomp_dispatch_entry_t recomp_dispatch_table[] = {\n")
    if 0x0006F22A not in entries: f.write("    { 0x0006F22Au, sub_0006F227 },\n")
    for a in entries:
        f.write(f"    {{ 0x{a:08X}u, sub_{a:08X} }},\n")
    f.write("};\n\n")
    f.write(f"const uint32_t recomp_dispatch_count = {len(entries)};\n")

shutil.copyfile("host/recomp_types.h", os.path.join(out_dir, "recomp_types.h"))

# Fix 1: Startup stack (1 MB) + checksum/decrypt stub bypass
p0 = pathlib.Path(out_dir) / "recomp_0000.c"
s0 = p0.read_text(encoding="utf-8")
s0 = s0.replace("esp = 0x10C0u; /* 0x000013D5: mov esp, 0x10c0 */", "esp = RECOMP_GUEST_STACK; /* 0x000013D5: mov esp, 0x10c0 */")
s0 = s0.replace("if (CMP_EQ(_flag_a, _flag_b)) goto L_000014B7; /* 0x00001491: je 0x14b7 */", "goto L_000014B7; /* 0x00001491: je 0x14b7 */")
s0 = s0.replace("L_000014BB:\n", "L_000014BB:\n    goto L_000014DD;\n", 1)
s0 = s0.replace("L_000014DE:\n", "L_000014DE:\n    goto L_0000151E;\n", 1)

# Fix 2: Memory manager compactor loop guard (prevent unsigned wrap when resizing last block)
s0 = s0.replace("L_0000CE32:\n", "    if ((int32_t)ebp <= 0) goto L_0000CE66;\nL_0000CE32:\n")
s0 = s0.replace("L_0000CE82:\n", "    if ((int32_t)ebp <= 0) goto L_0000CEBF;\nL_0000CE82:\n")
# Fix 2b: Early exit in sub_0000CEED skips push ecx, so pop eax at 0x0000CFCB must not pop return addr
s0 = s0.replace("void sub_0000CEED(void) {\n", "void sub_0000CEED(void) {\n    int _ceed_no_push = 0;\n", 1)
s0 = s0.replace("if (/* sub result */ CMP_BE(_flag_a, _flag_b)) goto L_0000CFB9; /* 0x0000CEFD: jbe 0xcfb9 */", "if (/* sub result */ CMP_BE(_flag_a, _flag_b)) { _ceed_no_push = 1; goto L_0000CFB9; } /* 0x0000CEFD: jbe 0xcfb9 */", 1)
s0 = s0.replace("eax = POP32_VAL(esp); /* 0x0000CFCB: pop eax */", "if (!_ceed_no_push) { eax = POP32_VAL(esp); } /* 0x0000CFCB: pop eax */", 1)
p0.write_text(s0, encoding="utf-8")

import glob
def _ff(d, m):
    return [f for f in sorted(glob.glob(d + chr(92) + chr(42) + chr(46) + chr(99))) if m in open(f, encoding=chr(117)+chr(116)+chr(102)+chr(45)+chr(56)).read()][0]
# Fix 3: SMC 16-channel audio mixer
p5 = pathlib.Path(_ff(out_dir, "sub_00080C42"))
s5, ok, msg = patch_103.patch2b_smc_mixer(p5.read_text(encoding="utf-8"))
print("patch2b:", ok, msg)
p5.write_text(s5, encoding="utf-8")

# Fix 4: Unwind recursive call in sub_000803E5 (0x00080587 pop eax; jmp 0x80f27)
for fn_c in sorted(pathlib.Path(out_dir).glob("recomp_000*.c")):
    txt = fn_c.read_text(encoding="utf-8")
    if "void sub_000803E5(void)" in txt:
        txt = txt.replace("void sub_000803E5(void) {", "static int g_803e5_unwind = 0;\nvoid sub_000803E5(void) {\n    g_803e5_unwind = 0;", 1)
        txt = txt.replace("eax = POP32_VAL(esp); /* 0x00080587: pop eax */", "g_803e5_unwind = 1; /* 0x00080587: unwind recursive 0x803e5 */", 1)
        txt = txt.replace("esp = esp + 4; /* 0x0008045C: add esp, 4 */", "g_803e5_unwind = 1; /* 0x0008045C: unwind recursive 0x803e5 */", 1)
        txt = txt.replace("goto L_00080F0E; /* 0x00080467: jmp 0x80f0e */", "goto L_00080EF1; /* 0x00080467: jmp 0x80ef1 */", 1)
        txt = txt.replace("RECOMP_CALL(sub_000803E5); /* 0x00080754: call 0x803e5 */\n    RECOMP_FLAGS_IN();", "RECOMP_CALL(sub_000803E5); /* 0x00080754: call 0x803e5 */\n    RECOMP_FLAGS_IN();\n    if (g_803e5_unwind) { ecx = POP32_VAL(esp); esi = POP32_VAL(esp); goto L_00080F27; }", 1)
        txt = txt.replace("RECOMP_CALL(sub_000803E5); /* 0x00080EE7: call 0x803e5 */\n    RECOMP_FLAGS_IN();", "RECOMP_CALL(sub_000803E5); /* 0x00080EE7: call 0x803e5 */\n    RECOMP_FLAGS_IN();\n    if (g_803e5_unwind) { g_803e5_unwind = 0; goto L_00080F27; } { uint32_t _p=esi; while(MEM8(_p) > 0 && MEM8(_p) <= 0x20u) _p++; if (MEM8(_p)==0x3Eu && MEM8(_p+1)>=0x41u && MEM8(_p+1)<=0x5Au && MEM8(_p+2)>=0x41u && MEM8(_p+2)<=0x5Au) goto L_00080F0E; }", 1)
        txt = txt.replace("L_00080DBA:\n", "L_00080DBA:\n    if ((int32_t)MEM32(0x7FFD4) > (int32_t)MEM32(0x7FFCC) && MEM8(esi) == 0x3Eu && MEM8(esi+1) >= 0x41u && MEM8(esi+1) <= 0x5Au && MEM8(esi+2) >= 0x41u && MEM8(esi+2) <= 0x5Au) goto L_00080F0E;\n", 1)
        txt = txt.replace("L_00080E68:\n", "L_00080E68:\n    if (MEM8(esi)==0x3Eu && MEM8(esi+1)>=0x41u && MEM8(esi+1)<=0x5Au && MEM8(esi+2)>=0x41u && MEM8(esi+2)<=0x5Au) goto L_00080F0E;\n", 1)
        fn_c.write_text(txt, encoding="utf-8")
        print("Patched sub_000803E5 unwind+emit in", fn_c.name)
smc = [
            ("/* 0x00081756: cmp edi, 0xffff */\n    _flag_a = (uint32_t)(edi); _flag_b = (uint32_t)(0xFFFFu);", "/* 0x00081756: cmp edi, [0x81758] */\n    _flag_a = (uint32_t)(edi); _flag_b = (uint32_t)(MEM32(0x81758));"),
            ("/* 0x00081780: cmp edi, 0xffff */\n    _flag_a = (uint32_t)(edi); _flag_b = (uint32_t)(0xFFFFu);", "/* 0x00081780: cmp edi, [0x81782] */\n    _flag_a = (uint32_t)(edi); _flag_b = (uint32_t)(MEM32(0x81782));"),
            ("SET_LO8(edx, 0); /* 0x0008178B: mov dl, 0 */", "SET_LO8(edx, MEM8(0x8178C)); /* 0x0008178B: mov dl, [0x8178c] */"),
            ("/* 0x0008179D: cmp edi, 0xffff */\n    _flag_a = (uint32_t)(edi); _flag_b = (uint32_t)(0xFFFFu);", "/* 0x0008179D: cmp edi, [0x8179f] */\n    _flag_a = (uint32_t)(edi); _flag_b = (uint32_t)(MEM32(0x8179F));"),
            ("edi = edi + 0xFFFFu; /* 0x000817AE: add edi, 0xffff */", "edi = edi + MEM32(0x817B0); /* 0x000817AE: add edi, [0x817b0] */"),
            ("/* 0x000817D0: cmp edi, 0xffff */\n    _flag_a = (uint32_t)(edi); _flag_b = (uint32_t)(0xFFFFu);", "/* 0x000817D0: cmp edi, [0x817d2] */\n    _flag_a = (uint32_t)(edi); _flag_b = (uint32_t)(MEM32(0x817D2));"),
            ("SET_LO8(edx, 0); /* 0x000817DB: mov dl, 0 */", "SET_LO8(edx, MEM8(0x817DC)); /* 0x000817DB: mov dl, [0x817dc] */"),
            ("/* 0x000817ED: cmp dl, 0x63 */\n    _flag_a = (uint32_t)(LO8(edx)) << 24; _flag_b = (uint32_t)(0x63u) << 24;", "/* 0x000817ED: cmp dl, [0x817ef] */\n    _flag_a = (uint32_t)(LO8(edx)) << 24; _flag_b = (uint32_t)(MEM8(0x817EF)) << 24;"),
            ("/* 0x000817F2: cmp dl, 0x63 */\n    _flag_a = (uint32_t)(LO8(edx)) << 24; _flag_b = (uint32_t)(0x63u) << 24;", "/* 0x000817F2: cmp dl, [0x817f4] */\n    _flag_a = (uint32_t)(LO8(edx)) << 24; _flag_b = (uint32_t)(MEM8(0x817F4)) << 24;"),
            ("/* 0x000817F7: cmp edi, 0xffff */\n    _flag_a = (uint32_t)(edi); _flag_b = (uint32_t)(0xFFFFu);", "/* 0x000817F7: cmp edi, [0x817f9] */\n    _flag_a = (uint32_t)(edi); _flag_b = (uint32_t)(MEM32(0x817F9));"),
            ("edi = edi + 0xFFFFu; /* 0x00081808: add edi, 0xffff */", "edi = edi + MEM32(0x8180A); /* 0x00081808: add edi, [0x8180a] */"),
        
            ("SET_HI8(edx, 0x10u); /* 0x0008177C: mov dh, 0x10 */", "SET_HI8(edx, MEM8(0x8177D)); /* 0x0008177C: mov dh, [0x8177d] */"),
            ("if (2u) _cf = (((ebx) >> 1) & 1u); /* 0x00081796: shr ebx, 2 */\n    if (2u) { _flag_a = recomp_flags_pack((ebx >> 2u), _cf, 0, 0); _flag_b = 0; _flag_k = FK_EFLAGS; }\n    ebx = ebx >> 2u; /* 0x00081796: shr ebx, 2 */", "{ uint8_t _sh = MEM8(0x81798); if (_sh) _cf = (((ebx) >> (_sh - 1)) & 1u); if (_sh) { _flag_a = recomp_flags_pack((ebx >> _sh), _cf, 0, 0); _flag_b = 0; _flag_k = FK_EFLAGS; } ebx = ebx >> _sh; } /* 0x00081796: shr ebx, [0x81798] */"),
            ("_flag_a = (uint32_t)(LO8(eax)) << 24; _flag_b = (uint32_t)(3) << 24;\n    SET_LO8(eax, LO8(eax) & 3); /* 0x00081799: and al, 3 */", "_flag_a = (uint32_t)(LO8(eax)) << 24; _flag_b = (uint32_t)(MEM8(0x8179A)) << 24;\n    SET_LO8(eax, LO8(eax) & MEM8(0x8179A)); /* 0x00081799: and al, [0x8179a] */"),
            ("if (recomp_cond_cf(_flag_k, _flag_a, _flag_b, CC_E, _cf)) goto L_000817A9; /* 0x0008179B: je 0x817a9 */", "if (MEM16(0x8179B) != 0xC08Bu && recomp_cond_cf(_flag_k, _flag_a, _flag_b, CC_E, _cf)) goto L_000817A9; /* 0x0008179B: je/nop */"),
            ("SET_HI8(edx, 0x10u); /* 0x000817C5: mov dh, 0x10 */", "SET_HI8(edx, MEM8(0x817C6)); /* 0x000817C5: mov dh, [0x817c6] */"),
            ("if (2u) _cf = (((ebx) >> 1) & 1u); /* 0x000817E6: shr ebx, 2 */\n    if (2u) { _flag_a = recomp_flags_pack((ebx >> 2u), _cf, 0, 0); _flag_b = 0; _flag_k = FK_EFLAGS; }\n    ebx = ebx >> 2u; /* 0x000817E6: shr ebx, 2 */", "{ uint8_t _sh = MEM8(0x817E8); if (_sh) _cf = (((ebx) >> (_sh - 1)) & 1u); if (_sh) { _flag_a = recomp_flags_pack((ebx >> _sh), _cf, 0, 0); _flag_b = 0; _flag_k = FK_EFLAGS; } ebx = ebx >> _sh; } /* 0x000817E6: shr ebx, [0x817e8] */"),
            ("_flag_a = (uint32_t)(LO8(eax)) << 24; _flag_b = (uint32_t)(3) << 24;\n    SET_LO8(eax, LO8(eax) & 3); /* 0x000817E9: and al, 3 */", "_flag_a = (uint32_t)(LO8(eax)) << 24; _flag_b = (uint32_t)(MEM8(0x817EA)) << 24;\n    SET_LO8(eax, LO8(eax) & MEM8(0x817EA)); /* 0x000817E9: and al, [0x817ea] */"),
            ("if (TEST_Z(_flag_a, _flag_b)) goto L_00081803; /* 0x000817EB: je 0x81803 */", "if (MEM16(0x817EB) != 0xC08Bu && TEST_Z(_flag_a, _flag_b)) goto L_00081803; /* 0x000817EB: je/nop */"),
            ("SET_LO8(eax, LO8(eax) + 0); /* 0x00080F01: add al, 0 */", "SET_LO8(eax, LO8(eax) + MEM8(0x80F02)); /* 0x00080F01: add al, [0x80f02] */"),
        
            ("SET_LO8(eax, LO8(eax) + 0); /* 0x00080768: add al, 0 */", "SET_LO8(eax, LO8(eax) + MEM8(0x80769)); /* 0x00080768: add al, [0x80769] */"),
            ("SET_LO8(eax, LO8(eax) + 0); /* 0x000809D9: add al, 0 */", "SET_LO8(eax, LO8(eax) + MEM8(0x809DA)); /* 0x000809D9: add al, [0x809da] */"),
            ("SET_LO8(eax, LO8(eax) + 0); /* 0x00080C65: add al, 0 */", "SET_LO8(eax, LO8(eax) + MEM8(0x80C66)); /* 0x00080C65: add al, [0x80c66] */"),
        ]
for o, n in smc:
    _hit = False
    for fn_c in sorted(pathlib.Path(out_dir).glob("recomp_000*.c")):
        txt = fn_c.read_text(encoding="utf-8")
        if o in txt:
            fn_c.write_text(txt.replace(o, n, 1), encoding="utf-8")
            _hit = True
            break
    assert _hit, f"missing SMC: {o}"
print("Patched sub_00081670/803E5 font SMC")
print("DONE:", stats)

# Fix 0x00092B13 ret in sub_000929CE (16-bit WAV return)
p5 = _ff(out_dir, "0x00092B13u")
s5 = open(p5, "r", encoding="utf-8").read()
old5 = "RECOMP_ITAIL(0x00092B13u); { RECOMP_REGS_OUT(); return; } /* falls through past a gap */"
new5 = "if (MEM32(esp) != RECOMP_RETADDR) { uint32_t _rt = MEM32(esp); esp += 4; RECOMP_FLAGS_OUT(); RECOMP_RET_JUMP(_rt); { RECOMP_REGS_OUT(); return; } } RECOMP_FLAGS_OUT(); esp += 4; { RECOMP_REGS_OUT(); return; } /* 0x00092B13: ret */"
assert old5 in s5, "0x00092B13 pattern not found"
open(p5, "w", encoding="utf-8").write(s5.replace(old5, new5, 1))
print("Patched 0x00092B13 ret in recomp_0005.c")

p6 = _ff(out_dir, "0x00150C37")
s6 = open(p6, encoding="utf-8").read()
for ia, ma in [(0x150C37,0x150C38),(0x150C46,0x150C47),(0x150C56,0x150C57),(0x150C77,0x150C78),(0x150C86,0x150C87),(0x150C96,0x150C97),(0x150D18,0x150D19),(0x150D29,0x150D2A),(0x150D3B,0x150D3C)]:
    o = f"_flag_a = (uint32_t)(LO8(eax)) << 24; _flag_b = (uint32_t)(0xFu) << 24;\n    _cf = (uint32_t)CMP_B(_flag_a, _flag_b);\n    SET_LO8(eax, LO8(eax) - 0xFu); /* 0x00{ia:06X}: sub al, 0xf */"
    n = f"_flag_a = (uint32_t)(LO8(eax)) << 24; _flag_b = (uint32_t)(MEM8(0x{ma:06X}u)) << 24;\n    _cf = (uint32_t)CMP_B(_flag_a, _flag_b);\n    SET_LO8(eax, LO8(eax) - MEM8(0x{ma:06X}u)); /* 0x00{ia:06X}: sub al, [0x{ma:06x}] */"
    assert o in s6, hex(ia)
    s6 = s6.replace(o, n, 1)
s6 = s6.replace("L_0014D5A6:\n", "L_0014D5A6:\n    if ((esi >> 28) != 0) { eax = ebx; { uint32_t _rt = MEM32(esp); esp += 4; RECOMP_FLAGS_OUT(); RECOMP_RET_JUMP(_rt); return; } }\n", 1)
open(p6, "w", encoding="utf-8").write(s6)
import re, capstone
_md3 = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
_img3 = open("af2_103.img", "rb").read()
p3 = _ff(out_dir, "sub_000678AB")
_l3 = open(p3, encoding="utf-8").read().splitlines()
_c3 = 0
for _i, _ln in enumerate(_l3):
    if "7fffffff" in _ln.lower():
        _ins = None
        for _j in [_i, _i+1, _i+2, _i+3, _i-1]:
            if 0 <= _j < len(_l3):
                _m = re.search(r"/\* 0x([0-9A-Fa-f]+):", _l3[_j])
                if _m:
                    _va = int(_m.group(1), 16)
                    _cand = next(_md3.disasm(_img3[_va:_va+15], _va))
                    if b"\xff\xff\xff\x7f" in _cand.bytes:
                        _ins = _cand
                        break
        assert _ins is not None, _ln
        assert _ins.bytes.count(b"\xff\xff\xff\x7f") == 1, hex(_va)
        _iva = _va + _ins.bytes.index(b"\xff\xff\xff\x7f")
        _l3[_i] = re.sub(r"0x7FFFFFFFu?", f"MEM32(0x{_iva:X}u)", _ln)
        _c3 += 1
open(p3, "w", encoding="utf-8").write("\n".join(_l3) + "\n")
print("Patched 3D SMC 0x7FFFFFFF lines:", _c3)
ws103 = patch_103.Workspace(out_dir)
rep103 = patch_103.Report()
for _fn in ws103.files.values():
    _t, _n, _c = patch_103.patch2_smc_shifts(_fn.text)
    _fn.set(_t)
    _t, _n, _c = patch_103.patch3_shade_clamp(_fn.text)
    _fn.set(_t)
_b103 = patch_103.find_lut_builder(ws103)
_c103 = patch_103.find_calibration(ws103)
_i103 = {"builders": _b103, "calibs": _c103, "pal_b": _b103[0][3] if len(_b103) == 1 else None}
patch_103.patch4_p20_lut(ws103, _i103, rep103)
patch_103.patch5_palette_markers(ws103, _i103, rep103)
patch_103.patch6a_fatal_busy(ws103, rep103)
patch_103.patch6b_shadow_repair(ws103, rep103)
for _f in ws103.all_files():
    if _f.dirty: _f.save(backup=False)
rep103.emit()
p4 = _ff(out_dir, "L_0006F5C3:")
s4 = open(p4, encoding="utf-8").read()
s4 = "extern unsigned int af2_bake_pal; extern int af2_bake_done; extern unsigned int af2_pal_hash(void);\n" + s4
s4 = s4.replace("L_0006F5C3:\n", "L_0006F5C3:\n    af2_bake_done = 0;\n", 1)
s4 = s4.replace("/* 0x0006F691: call 0xcc6d */\n    RECOMP_FLAGS_IN();", "/* 0x0006F691: call 0xcc6d */\n    RECOMP_FLAGS_IN();\n    af2_bake_pal = af2_pal_hash(); af2_bake_done = 1;", 1)
p6 = _ff(out_dir, "0x00150C37")
s6 = open(p6, encoding="utf-8").read()
ph = "unsigned int af2_bake_pal = 0; int af2_bake_done = 0; unsigned int af2_pal_hash(void) { unsigned int h = 2166136261u; for (unsigned int i = 0; i < 768u; i++) h = (h ^ MEM8(0x15B590u + i)) * 16777619u; return h; }\n"
reb = "    \n    if (af2_bake_done && af2_pal_hash() != af2_bake_pal && MEM32(0x150E40u) != 0 && MEM32(0x150E40u) != 0xDEED0000u && MEM32(0x150E44u) != 0 && MEM32(0x150E44u) != 0xDEED0000u) { af2_bake_done = 0; if (MEM32(0x150E40u) != 0) { edx = 0x150E40u; RECOMP_CALL(sub_0000CC6D); RECOMP_FLAGS_IN(); } if (MEM32(0x150E44u) != 0) { edx = 0x150E44u; RECOMP_CALL(sub_0000CC6D); RECOMP_FLAGS_IN(); } if (MEM32(0x150E48u) != 0) { edx = 0x150E48u; RECOMP_CALL(sub_0000CC6D); RECOMP_FLAGS_IN(); } RECOMP_CALL(sub_00150E4C); RECOMP_FLAGS_IN(); RECOMP_CALL(sub_00153065); RECOMP_FLAGS_IN(); RECOMP_CALL(sub_0006F6CF); RECOMP_FLAGS_IN(); RECOMP_CALL(sub_0006B058); RECOMP_FLAGS_IN(); RECOMP_CALL(sub_0006F5C3); RECOMP_FLAGS_IN(); af2_bake_pal = af2_pal_hash(); af2_bake_done = 1; }\n    RECOMP_FLAGS_OUT(); esp += 4; { RECOMP_REGS_OUT(); return; } /* 0x0014D819: ret  */"
assert "RECOMP_CALL(sub_001550BB); /* 0x0014D706: call 0x1550bb */" in s6
s6 = s6.replace("void sub_0014D6DB", ph + "void sub_0014D6DB", 1).replace("    RECOMP_FLAGS_OUT(); esp += 4; { RECOMP_REGS_OUT(); return; } /* 0x0014D819: ret  */", reb, 1)
open(p6, "w", encoding="utf-8").write(s6)
print("Patched AF2 palette/bake sync OK")
s4 = s4.replace("void sub_00071E70(void) {\n", "static int g_71e70_early = 0;\nvoid sub_00071E70(void) {\n", 1)
assert "L_00071F12:\n    eax = POP32_VAL(esp);" in s4
s4 = s4.replace("L_00071F12:\n    eax = POP32_VAL(esp);", "L_00071F12:\n    g_71e70_early = 1;\n    eax = POP32_VAL(esp);", 1)
_uw = "    if (g_71e70_early) { g_71e70_early = 0; RECOMP_FLAGS_OUT(); return; }" + chr(10)
for _lbl in ["L_00071F89:\n    RECOMP_CALL(sub_00071E70);", "L_00071FA1:\n    RECOMP_CALL(sub_00071E70);", "L_00071FAF:\n    RECOMP_CALL(sub_00071E70);"]:
    assert _lbl in s4, _lbl
    s4 = s4.replace(_lbl, _lbl + "\n" + _uw, 1)
open(p4, "w", encoding="utf-8").write(s4)
print("Patched sub_00071E70 2-frame unwind")
# p2_rd = os.path.join(out_dir, "recomp_0002.c")
# s2_rd = open(p2_rd, encoding="utf-8").read()
# assert "/* 0x00039037: mul esi */" in s2_rd
# s2_rd = s2_rd.replace("{ uint64_t _r = (uint64_t)eax * (uint32_t)(esi); /* 0x00039037: mul esi */", "if ((eax >> 28) != 0) eax = 0; if ((ecx >> 28) != 0) ecx = 0; if ((edx >> 28) != 0) edx = 0; if ((esi >> 28) != 0) esi = 0x162A07F8u; { uint64_t _r = (uint64_t)eax * (uint32_t)(esi); /* 0x00039037: mul esi */")
# open(p2_rd, "w", encoding="utf-8").write(s2_rd)
p3_rd = _ff(out_dir, "0x67D34")
s3_rd = open(p3_rd, encoding="utf-8").read()
assert "{ _itail_tgt = (uint32_t)(MEM32(0x67D34)); goto _ljump; }" in s3_rd
s3_rd = s3_rd.replace("{ _itail_tgt = (uint32_t)(MEM32(0x67D34)); goto _ljump; }", "{ _itail_tgt = (uint32_t)(MEM32(0x67D34)); if (_itail_tgt < 0x1000u || (_itail_tgt >> 24) != 0) _itail_tgt = 0x000679E7u; goto _ljump; }")
open(p3_rd, "w", encoding="utf-8").write(s3_rd)
p0_g = os.path.join(out_dir, "recomp_0000.c")
s0_g = open(p0_g, encoding="utf-8").read()
s0_g = s0_g.replace("L_00014532:\n", "L_00014532:\n    { static int _b14532 = 0; if (_b14532) { RECOMP_FLAGS_OUT(); esp += 4; { RECOMP_REGS_OUT(); return; } } _b14532 = 1; }\n")
open(p0_g, "w", encoding="utf-8").write(s0_g)
p1_g = os.path.join(out_dir, "recomp_0001.c")
s1_g = open(p1_g, encoding="utf-8").read()
s1_g = s1_g.replace("L_00023F50:\n", "L_00023F50:\n    uint32_t _saved_esp_23f50 = esp;\n", 1).replace("L_00026087:\n", "L_00026087:\n    esp = _saved_esp_23f50;\n", 1)
open(p1_g, "w", encoding="utf-8").write(s1_g)
# p2_fix = os.path.join(out_dir, "recomp_0002.c")
# s2_fix = open(p2_fix, encoding="utf-8").read()
# assert "RECOMP_CALL(sub_0006D39E); /* 0x00039024: call 0x6d39e */" in s2_fix
# s2_fix = s2_fix.replace("RECOMP_CALL(sub_0006D39E); /* 0x00039024: call 0x6d39e */", "RECOMP_CALL(sub_0006D39E); /* 0x00039024: call 0x6d39e */ if ((eax>>28)!=0) eax=0; if ((ecx>>28)!=0) ecx=0; if ((edx>>28)!=0) edx=0; if ((esi>>28)!=0) esi=0x162A07F8u;")
# open(p2_fix, "w", encoding="utf-8").write(s2_fix)
p6_d5 = _ff(out_dir, "L_0014D5A6:")
s6_d5 = open(p6_d5, encoding="utf-8").read()
old_d5 = "if ((esi >> 28) != 0) { eax = ebx; { uint32_t _rt = MEM32(esp); esp += 4; RECOMP_FLAGS_OUT(); RECOMP_RET_JUMP(_rt); return; } }"
assert old_d5 in s6_d5
s6_d5 = s6_d5.replace(old_d5, "if ((esi >> 28) != 0) { eax = ebx; goto L_0014D5B0; }", 1)
open(p6_d5, "w", encoding="utf-8").write(s6_d5)
p3_f0 = _ff(out_dir, "0x0006F0D3")
s3_f0 = open(p3_f0, encoding="utf-8").read()
for va_sh, va_b in [(0x0006F0D3, 0x0006F0D5), (0x0006F14A, 0x0006F14C)]:
    pat = f"    if (10u) _cf = (((eax) >> 22) & 1u); /* 0x{va_sh:08X}: shl eax, 0xa */\n    if (10u) {{ _flag_a = recomp_flags_pack((eax << 10u), _cf, 0, 0); _flag_b = 0; _flag_k = FK_EFLAGS; }}\n    eax = eax << 10u; /* 0x{va_sh:08X}: shl eax, 0xa */"
    rep_s = f"    if ((MEM8(0x{va_b:08X}u) & 31)) _cf = (((MEM8(0x{va_b:08X}u) & 31)) <= 32 ? (((eax) >> (32 - (MEM8(0x{va_b:08X}u) & 31))) & 1u) : 0u);\n    if ((MEM8(0x{va_b:08X}u) & 31)) {{ _flag_a = recomp_flags_pack((eax << (MEM8(0x{va_b:08X}u) & 31)), _cf, 0, 0); _flag_b = 0; _flag_k = FK_EFLAGS; }}\n    eax = eax << (MEM8(0x{va_b:08X}u) & 31); /* 0x{va_sh:08X}: dynamic mip shift */"
    assert pat in s3_f0, hex(va_sh)
    s3_f0 = s3_f0.replace(pat, rep_s, 1)
open(p3_f0, "w", encoding="utf-8").write(s3_f0)
# p2_c = os.path.join(out_dir, "recomp_0002.c")
# s2_c = open(p2_c, encoding="utf-8").read()
# anc = "MEM32(0x67538) = eax; /* 0x00038F15: mov dword ptr [0x67538], eax */"
# assert anc in s2_c
# s2_c = s2_c.replace(anc, anc + " if ((MEM32(0x67538) >> 28) != 0) { MEM32(0x15E90) = 0; edi = 0; eax = MEM32(ebx * 4 + 0x576EC); MEM32(0x67538) = eax; }")
# open(p2_c, "w", encoding="utf-8").write(s2_c)
from af2_gfx_patch import apply_gfx_patches; apply_gfx_patches(out_dir)
import json
for _fn, _pairs in json.load(open("smc_extra.json", encoding="utf-8")).items():
    _fp = os.path.join(out_dir, _fn)
    _tx = open(_fp, encoding="utf-8").read()
    for _o, _n in _pairs:
        _tx = _tx.replace(_o, _n)
    open(_fp, "w", encoding="utf-8").write(_tx)
print("OK_ALL_PATCHES")
