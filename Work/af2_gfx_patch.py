import os, json

def apply_gfx_patches(out_dir):
    rules = json.load(open(os.path.join(os.path.dirname(__file__), "gfx_rules.json"), encoding="utf-8"))
    for fn in sorted(os.listdir(out_dir)):
        if not (fn.startswith("recomp_000") and fn.endswith(".c")): continue
        fp = os.path.join(out_dir, fn)
        lines = open(fp, encoding="utf-8").read().splitlines(True)
        c1 = c2 = 0
        for idx in range(len(lines) - 1):
            st = lines[idx].lstrip()
            if st.startswith(("MEM8(", "SET_LO8(", "SET_HI8(")):
                if "_aa + _ab + _ac" in st and "recomp_flags_adc(" in lines[idx+1]:
                    lines[idx+1] = lines[idx+1].replace("recomp_flags_adc(", "recomp_flags_adc8(")
                    c1 += 1
                elif "_sa - _sb - _sc" in st and "recomp_flags_sbb(" in lines[idx+1]:
                    lines[idx+1] = lines[idx+1].replace("recomp_flags_sbb(", "recomp_flags_sbb8(")
                    c2 += 1
        s = "".join(lines)
        cr = 0
        for old, new in rules:
            if old in s:
                s = s.replace(old, new)
                cr += 1
        for ent in ["RECOMP_ENTER(0x0006FB4Au);", "RECOMP_ENTER(0x0006FD36u);"]:
            tgt = ent + "\n    af2_bake_done = 0;"
            if ent in s and tgt not in s:
                s = s.replace(ent, tgt, 1)
        if "void sub_00023F50" in s and "_saved_esp_23f50" in s:
            od = "default: RECOMP_ITAIL(_itail_tgt); { RECOMP_REGS_OUT(); return; }"
            nd = "default: esp = _saved_esp_23f50; RECOMP_ITAIL(_itail_tgt); { RECOMP_REGS_OUT(); return; }"
            i23 = s.find("void sub_00023F50")
            if od in s[i23:] and nd not in s[i23:]: s = s[:i23] + s[i23:].replace(od, nd, 1)
        oic = "RECOMP_ICALL(MEM32(edi * 4 + 0xBF328)); /* 0x00015704: call dword ptr [edi*4 + 0xbf328] */"
        nic = "if (MEM32(edi * 4 + 0xBF328) != 0x00015713u) RECOMP_ICALL(MEM32(edi * 4 + 0xBF328)); /* 0x00015704: call dword ptr [edi*4 + 0xbf328] */"
        if oic in s: s = s.replace(oic, nic, 1)
        for base in (0x38BA0, 0x38C00, 0x38C60, 0x38CC0):
            s = s.replace(f"ecx = 0x12345678u; /* 0x{base:08X}: mov ecx, 0x12345678 */", f"ecx = MEM32(0x{base+1:X}u); /* 0x{base:08X}: mov ecx, smc */")
            s = s.replace(f"_flag_a = (uint32_t)(esi); _flag_b = (uint32_t)(0x12345678u);\n    _cf = (uint32_t)((uint32_t)(_flag_a + _flag_b) < (uint32_t)_flag_a);\n    esi = esi + 0x12345678u; /* 0x{base+15:08X}: add esi, 0x12345678 */", f"_flag_a = (uint32_t)(esi); _flag_b = (uint32_t)(MEM32(0x{base+17:X}u));\n    _cf = (uint32_t)((uint32_t)(_flag_a + _flag_b) < (uint32_t)_flag_a);\n    esi = esi + MEM32(0x{base+17:X}u); /* 0x{base+15:08X}: add esi, smc */")
        open(fp, "w", encoding="utf-8").write(s)
        if c1 or c2 or cr: print(f"[gfx] {fn}: rules={cr}, adc8={c1}, sbb8={c2}")
