#!/usr/bin/env python3
"""Patch XNU (post window-outside-memory-adoption.patch) for bounded 3-aperture outside memory.

Adopts up to 3 independent, twig-aligned outside apertures (each <= 4 GiB):
  Slot 0: low bank      [0x80000000, gPhysBase)          (~1.28 GiB usable)
  Slot 1: high fragment [0x880000000, 0x8BC000000)       (~948 MiB)
  Slot 2: upper 4 GiB   [0xA00000000, 0xB00000000)       (~4.0 GiB)

Excludes [gPhysBase, gPhysBase + gPhysSize), /chosen/darwinboot-memory-outside-kept,
and the 0x9FFDF0000..0xA00000000 Boot Stamps / PRAM hole.
"""
import pathlib
import re
import sys


def patch_file(xnu: pathlib.Path, rel: str, edits: list[tuple[str, str, str]]) -> None:
    p = xnu / rel
    s = p.read_text(encoding='utf-8')
    for desc, old, new in edits:
        if old not in s:
            raise SystemExit(f'Anchor not found in {rel} [{desc}]')
        count = s.count(old)
        if count != 1:
            raise SystemExit(f'Anchor not unique ({count}x) in {rel} [{desc}]')
        s = s.replace(old, new, 1)
    p.write_text(s, encoding='utf-8')
    print(f'Patched {rel} ({len(edits)} edits)')


def apply(xnu: pathlib.Path) -> None:
    if 'vm_outside_apertures' in (xnu / 'osfmk/arm/pmap/pmap_data.h').read_text(encoding='utf-8'):
        print('3-aperture outside-memory patch already present')
        return

    # 1. osfmk/arm/pmap/pmap_data.h
    patch_file(xnu, 'osfmk/arm/pmap/pmap_data.h', [
        ('aperture struct & externs',
         'extern pmap_paddr_t vm_outside_first_phys, vm_outside_last_phys;\n'
         'extern unsigned int vm_outside_first_index;\n'
         'extern uint64_t *vm_outside_valid;',
         '#define VM_OUTSIDE_APERTURES 3u\n'
         'struct vm_outside_aperture {\n'
         '\tpmap_paddr_t first_phys;\n'
         '\tpmap_paddr_t last_phys;\n'
         '\tunsigned int first_index;\n'
         '\tuint64_t *valid;\n'
         '};\n'
         'extern struct vm_outside_aperture vm_outside_apertures[VM_OUTSIDE_APERTURES];\n'
         'extern unsigned int vm_outside_aperture_count;\n'
         'extern pmap_paddr_t vm_outside_first_phys, vm_outside_last_phys;\n'
         'extern unsigned int vm_outside_first_index;\n'
         'extern uint64_t *vm_outside_valid;'),
        ('pa_valid multi-aperture',
         'static inline bool\n'
         'pa_valid(pmap_paddr_t pa)\n'
         '{\n'
         '\tif (__probable(pa >= vm_first_phys)) {\n'
         '\t\treturn pa < vm_last_phys;\n'
         '\t}\n'
         '\tif ((pa < vm_outside_first_phys) || (pa >= vm_outside_last_phys)) {\n'
         '\t\treturn false;\n'
         '\t}\n'
         '\tconst unsigned int page = (unsigned int)atop(pa - vm_outside_first_phys);\n'
         '\treturn (os_atomic_load(&vm_outside_valid[page / 64], relaxed) >> (page % 64)) & 1;\n'
         '}',
         'static inline bool\n'
         'pa_valid(pmap_paddr_t pa)\n'
         '{\n'
         '\tif (__probable((pa >= vm_first_phys) && (pa < vm_last_phys))) {\n'
         '\t\treturn true;\n'
         '\t}\n'
         '\tfor (unsigned int i = 0; i < vm_outside_aperture_count; i++) {\n'
         '\t\tconst struct vm_outside_aperture * const a = &vm_outside_apertures[i];\n'
         '\t\tif ((pa >= a->first_phys) && (pa < a->last_phys)) {\n'
         '\t\t\tconst unsigned int page = (unsigned int)atop(pa - a->first_phys);\n'
         '\t\t\treturn (os_atomic_load(&a->valid[page / 64], relaxed) >> (page % 64)) & 1;\n'
         '\t\t}\n'
         '\t}\n'
         '\treturn false;\n'
         '}'),
        ('pa_index multi-aperture',
         'static inline unsigned int\n'
         'pa_index(pmap_paddr_t pa)\n'
         '{\n'
         '\tif (__probable(pa >= vm_first_phys)) {\n'
         '\t\treturn (unsigned int)atop(pa - vm_first_phys);\n'
         '\t}\n'
         '\treturn vm_outside_first_index + (unsigned int)atop(pa - vm_outside_first_phys);\n'
         '}',
         'static inline unsigned int\n'
         'pa_index(pmap_paddr_t pa)\n'
         '{\n'
         '\tif (__probable((pa >= vm_first_phys) && (pa < vm_last_phys))) {\n'
         '\t\treturn (unsigned int)atop(pa - vm_first_phys);\n'
         '\t}\n'
         '\tfor (unsigned int i = 0; i < vm_outside_aperture_count; i++) {\n'
         '\t\tconst struct vm_outside_aperture * const a = &vm_outside_apertures[i];\n'
         '\t\tif ((pa >= a->first_phys) && (pa < a->last_phys)) {\n'
         '\t\t\treturn a->first_index + (unsigned int)atop(pa - a->first_phys);\n'
         '\t\t}\n'
         '\t}\n'
         '\treturn (unsigned int)atop(pa - vm_first_phys);\n'
         '}'),
        ('pai_to_pa multi-aperture',
         'static inline pmap_paddr_t\n'
         'pai_to_pa(unsigned int pai)\n'
         '{\n'
         '\tif (__probable(pai < vm_outside_first_index)) {\n'
         '\t\treturn vm_first_phys + ((pmap_paddr_t)pai << PAGE_SHIFT);\n'
         '\t}\n'
         '\treturn vm_outside_first_phys + ((pmap_paddr_t)(pai - vm_outside_first_index) << PAGE_SHIFT);\n'
         '}',
         'static inline pmap_paddr_t\n'
         'pai_to_pa(unsigned int pai)\n'
         '{\n'
         '\tif (__probable(pai < vm_outside_first_index)) {\n'
         '\t\treturn vm_first_phys + ((pmap_paddr_t)pai << PAGE_SHIFT);\n'
         '\t}\n'
         '\tfor (unsigned int i = vm_outside_aperture_count; i > 0; i--) {\n'
         '\t\tconst struct vm_outside_aperture * const a = &vm_outside_apertures[i - 1];\n'
         '\t\tif (pai >= a->first_index) {\n'
         '\t\t\treturn a->first_phys + ((pmap_paddr_t)(pai - a->first_index) << PAGE_SHIFT);\n'
         '\t\t}\n'
         '\t}\n'
         '\treturn vm_first_phys + ((pmap_paddr_t)pai << PAGE_SHIFT);\n'
         '}'),
    ])

    # 2. osfmk/arm64/arm_vm_init.c
    arm_vm = (xnu / 'osfmk/arm64/arm_vm_init.c').read_text(encoding='utf-8')
    old_va_16k = (
        '\tarm_vm_outside_init();\n'
        '\tif (arm_vm_outside_end != 0) {\n'
        '\t\t/*\n'
        '\t\t * The aperture\'s addresses for the memory outside the span: below the static region, 4 GiB and the\n'
        '\t\t * span\'s own length (to a whole L1 entry) under it, far above the low globals\' alias at the bottom.\n'
        '\t\t */\n'
        '\t\tconst vm_map_address_t under = (gVirtBase & ~((vm_map_address_t)ARM_TT_L1_OFFMASK)) - ((vm_map_address_t)4 << 30);\n'
        '\t\tconst vm_map_size_t length = arm_vm_outside_end - arm_vm_outside_base;\n'
        '\n'
        '#if defined(__ARM_16K_PG__) && __ARM_16K_PG__\n'
        '\t\t/* On 16 KiB pages ARM_TT_L1_SIZE is 64 GiB; under already sits inside the dedicated 64 GiB L1 below gVirtBase. */\n'
        '\t\tarm_vm_outside_va = under - ROUND_TWIG(length);\n'
        '#else\n'
        '\t\tarm_vm_outside_va = under - ROUND_L1(length);\n'
        '#endif\n'
        '\t\tarm_vm_outside_va_end = arm_vm_outside_va + length;\n'
        '\t\tif (arm_vm_outside_va < VM_MIN_KERNEL_AND_KEXT_ADDRESS + ((vm_map_address_t)4 << 30) || arm_vm_outside_va >= under) {\n'
        '\t\t\tpanic("%s: no addresses below the static region for the memory outside the span", __func__);\n'
        '\t\t}\n'
        '\t}'
    )
    old_va_plain = (
        '\tarm_vm_outside_init();\n'
        '\tif (arm_vm_outside_end != 0) {\n'
        '\t\t/*\n'
        '\t\t * The aperture\'s addresses for the memory outside the span: below the static region, 4 GiB and the\n'
        '\t\t * span\'s own length (to a whole L1 entry) under it, far above the low globals\' alias at the bottom.\n'
        '\t\t */\n'
        '\t\tconst vm_map_address_t under = (gVirtBase & ~((vm_map_address_t)ARM_TT_L1_OFFMASK)) - ((vm_map_address_t)4 << 30);\n'
        '\t\tconst vm_map_size_t length = arm_vm_outside_end - arm_vm_outside_base;\n'
        '\n'
        '\t\tarm_vm_outside_va = under - ROUND_L1(length);\n'
        '\t\tarm_vm_outside_va_end = arm_vm_outside_va + length;\n'
        '\t\tif (arm_vm_outside_va < VM_MIN_KERNEL_AND_KEXT_ADDRESS + ((vm_map_address_t)4 << 30) || arm_vm_outside_va >= under) {\n'
        '\t\t\tpanic("%s: no addresses below the static region for the memory outside the span", __func__);\n'
        '\t\t}\n'
        '\t}'
    )
    if old_va_16k in arm_vm:
        va_anchor = old_va_16k
    elif old_va_plain in arm_vm:
        va_anchor = old_va_plain
    else:
        raise SystemExit('arm_vm_outside_va anchor not found in arm_vm_init.c')

    m_ranges = re.search(r'#define ARM_VM_OUTSIDE_RANGES (?:16|64)\n', arm_vm)
    if not m_ranges:
        raise SystemExit('ARM_VM_OUTSIDE_RANGES anchor not found in arm_vm_init.c')
    m_init = re.search(
        r'static void\narm_vm_outside_init\(void\)\n\{.*?\n\tarm_vm_outside_end = high;\n\}',
        arm_vm,
        re.S,
    )
    if not m_init:
        raise SystemExit('arm_vm_outside_init anchor not found in arm_vm_init.c')

    patch_file(xnu, 'osfmk/arm64/arm_vm_init.c', [
        ('outside aperture globals',
         m_ranges.group(0) +
         'SECURITY_READ_ONLY_LATE(pmap_paddr_t)                   arm_vm_outside_base;\n'
         'SECURITY_READ_ONLY_LATE(pmap_paddr_t)                   arm_vm_outside_end;\n'
         'SECURITY_READ_ONLY_LATE(vm_map_address_t)               arm_vm_outside_va;\n'
         'SECURITY_READ_ONLY_LATE(vm_map_address_t)               arm_vm_outside_va_end;',
         '#define ARM_VM_OUTSIDE_RANGES 64\n'
         '#define ARM_VM_OUTSIDE_APERTURES 3u\n'
         '#define UKE_LOW_BANK_BASE   0x80000000ULL\n'
         '#define UKE_HIGH_FRAG_BASE  0x880000000ULL\n'
         '#define UKE_HIGH_FRAG_END   0x8BC000000ULL\n'
         '#define UKE_UPPER_4G_BASE   0xA00000000ULL\n'
         '#define UKE_UPPER_4G_END    0xB00000000ULL\n'
         '#define UKE_HOLE_GUARD_BASE 0x9FFDF0000ULL\n'
         '#define UKE_HOLE_GUARD_END  0xA00000000ULL\n'
         'struct arm_vm_outside_aperture {\n'
         '\tpmap_paddr_t base;\n'
         '\tpmap_paddr_t end;\n'
         '\tvm_map_address_t va;\n'
         '\tvm_map_address_t va_end;\n'
         '};\n'
         'SECURITY_READ_ONLY_LATE(struct arm_vm_outside_aperture) arm_vm_outside_apertures[ARM_VM_OUTSIDE_APERTURES];\n'
         'SECURITY_READ_ONLY_LATE(unsigned int)                   arm_vm_outside_aperture_count;\n'
         'SECURITY_READ_ONLY_LATE(pmap_paddr_t)                   arm_vm_outside_base;\n'
         'SECURITY_READ_ONLY_LATE(pmap_paddr_t)                   arm_vm_outside_end;\n'
         'SECURITY_READ_ONLY_LATE(vm_map_address_t)               arm_vm_outside_va;\n'
         'SECURITY_READ_ONLY_LATE(vm_map_address_t)               arm_vm_outside_va_end;'),
        ('arm_vm_outside_init 3-aperture scan',
         m_init.group(0),
         'static void\n'
         'arm_vm_outside_add_clipped(uint64_t base, uint64_t end, const uint8_t *reserved, unsigned int reserved_size,\n'
         '    pmap_paddr_t *slot_low, pmap_paddr_t *slot_high, bool *slot_used, unsigned int slot)\n'
         '{\n'
         '\tconst uint64_t wbase = (uint64_t)gPhysBase;\n'
         '\tconst uint64_t wend  = wbase + (uint64_t)gPhysSize;\n'
         '\t/* Exclude active primary DRAM window [gPhysBase, gPhysBase + gPhysSize). */\n'
         '\tif (gPhysSize != 0 && base < wend && end > wbase) {\n'
         '\t\tif (base < wbase) {\n'
         '\t\t\tarm_vm_outside_add_clipped(base, wbase, reserved, reserved_size, slot_low, slot_high, slot_used, slot);\n'
         '\t\t}\n'
         '\t\tif (end > wend) {\n'
         '\t\t\tarm_vm_outside_add_clipped(wend, end, reserved, reserved_size, slot_low, slot_high, slot_used, slot);\n'
         '\t\t}\n'
         '\t\treturn;\n'
         '\t}\n'
         '\t/* Preserve 0x9FFDF0000..0xA00000000 Boot Stamps / PRAM hole. */\n'
         '\tif (base < UKE_HOLE_GUARD_END && end > UKE_HOLE_GUARD_BASE) {\n'
         '\t\tif (base < UKE_HOLE_GUARD_BASE) {\n'
         '\t\t\tarm_vm_outside_add_clipped(base, UKE_HOLE_GUARD_BASE, reserved, reserved_size, slot_low, slot_high, slot_used, slot);\n'
         '\t\t}\n'
         '\t\tif (end > UKE_HOLE_GUARD_END) {\n'
         '\t\t\tarm_vm_outside_add_clipped(UKE_HOLE_GUARD_END, end, reserved, reserved_size, slot_low, slot_high, slot_used, slot);\n'
         '\t\t}\n'
         '\t\treturn;\n'
         '\t}\n'
         '\tconst unsigned int before = arm_vm_outside_count;\n'
         '\tarm_vm_outside_add(base, end, reserved, reserved_size, 0);\n'
         '\tfor (unsigned int k = before; k < arm_vm_outside_count; k++) {\n'
         '\t\tif (!slot_used[slot]) {\n'
         '\t\t\tslot_low[slot] = arm_vm_outside_table[k].base;\n'
         '\t\t\tslot_high[slot] = arm_vm_outside_table[k].end;\n'
         '\t\t\tslot_used[slot] = true;\n'
         '\t\t} else {\n'
         '\t\t\tslot_low[slot] = MIN(slot_low[slot], arm_vm_outside_table[k].base);\n'
         '\t\t\tslot_high[slot] = MAX(slot_high[slot], arm_vm_outside_table[k].end);\n'
         '\t\t}\n'
         '\t}\n'
         '}\n\n'
         'static void\n'
         'arm_vm_outside_init(void)\n'
         '{\n'
         '\tDTEntry chosen;\n'
         '\tconst uint8_t *pairs, *reserved = NULL;\n'
         '\tunsigned int pairs_size, reserved_size = 0;\n'
         '\tuint32_t wanted = 1;\n'
         '\tuint64_t base, end;\n'
         '\tconst uint64_t ap_base[ARM_VM_OUTSIDE_APERTURES] = { UKE_LOW_BANK_BASE, UKE_HIGH_FRAG_BASE, UKE_UPPER_4G_BASE };\n'
         '\tconst uint64_t ap_end[ARM_VM_OUTSIDE_APERTURES]  = { (uint64_t)gPhysBase, UKE_HIGH_FRAG_END, UKE_UPPER_4G_END };\n'
         '\tpmap_paddr_t slot_low[ARM_VM_OUTSIDE_APERTURES] = { 0 };\n'
         '\tpmap_paddr_t slot_high[ARM_VM_OUTSIDE_APERTURES] = { 0 };\n'
         '\tbool slot_used[ARM_VM_OUTSIDE_APERTURES] = { false };\n'
         '\n'
         '\tPE_parse_boot_argn("memory-outside", &wanted, sizeof(wanted));\n'
         '\tif (!wanted || SecureDTLookupEntry(NULL, "/chosen", &chosen) != kSuccess ||\n'
         '\t    SecureDTGetProperty(chosen, "darwinboot-memory-outside", (void const **)&pairs, &pairs_size) != kSuccess) {\n'
         '\t\treturn;\n'
         '\t}\n'
         '\tif (SecureDTGetProperty(chosen, "darwinboot-memory-outside-kept", (void const **)&reserved, &reserved_size) != kSuccess) {\n'
         '\t\treserved = NULL;\n'
         '\t\treserved_size = 0;\n'
         '\t}\n'
         '\tfor (unsigned int i = 0; arm_vm_outside_pair(pairs, pairs_size, i, &base, &end); i++) {\n'
         '\t\tif (end <= base) {\n'
         '\t\t\tcontinue;\n'
         '\t\t}\n'
         '\t\tfor (unsigned int s = 0; s < ARM_VM_OUTSIDE_APERTURES; s++) {\n'
         '\t\t\tif (ap_end[s] <= ap_base[s] || end <= ap_base[s] || base >= ap_end[s]) {\n'
         '\t\t\t\tcontinue;\n'
         '\t\t\t}\n'
         '\t\t\tconst uint64_t cb = MAX(base, ap_base[s]);\n'
         '\t\t\tconst uint64_t ce = MIN(end, ap_end[s]);\n'
         '\t\t\tif (ce > cb) {\n'
         '\t\t\t\tarm_vm_outside_add_clipped(cb, ce, reserved, reserved_size, slot_low, slot_high, slot_used, s);\n'
         '\t\t\t}\n'
         '\t\t}\n'
         '\t}\n'
         '\tarm_vm_outside_aperture_count = 0;\n'
         '\tfor (unsigned int s = 0; s < ARM_VM_OUTSIDE_APERTURES; s++) {\n'
         '\t\tif (!slot_used[s]) {\n'
         '\t\t\tcontinue;\n'
         '\t\t}\n'
         '\t\tpmap_paddr_t low = slot_low[s] & ~((pmap_paddr_t)ARM_TT_TWIG_OFFMASK);\n'
         '\t\tpmap_paddr_t high = (slot_high[s] + ARM_TT_TWIG_OFFMASK) & ~((pmap_paddr_t)ARM_TT_TWIG_OFFMASK);\n'
         '\t\tif (s == 0 && high > gPhysBase) {\n'
         '\t\t\thigh = gPhysBase & ~((pmap_paddr_t)ARM_TT_TWIG_OFFMASK);\n'
         '\t\t}\n'
         '\t\tif (high <= low || high - low > ((pmap_paddr_t)4 << 30)) {\n'
         '\t\t\tcontinue;\n'
         '\t\t}\n'
         '\t\tarm_vm_outside_apertures[arm_vm_outside_aperture_count].base = low;\n'
         '\t\tarm_vm_outside_apertures[arm_vm_outside_aperture_count].end  = high;\n'
         '\t\tarm_vm_outside_aperture_count++;\n'
         '\t}\n'
         '\tunsigned int kept = 0;\n'
         '\tfor (unsigned int i = 0; i < arm_vm_outside_count; i++) {\n'
         '\t\tbool ok = false;\n'
         '\t\tfor (unsigned int a = 0; a < arm_vm_outside_aperture_count; a++) {\n'
         '\t\t\tif (arm_vm_outside_table[i].base >= arm_vm_outside_apertures[a].base &&\n'
         '\t\t\t    arm_vm_outside_table[i].end <= arm_vm_outside_apertures[a].end) {\n'
         '\t\t\t\tok = true;\n'
         '\t\t\t\tbreak;\n'
         '\t\t\t}\n'
         '\t\t}\n'
         '\t\tif (ok) {\n'
         '\t\t\tarm_vm_outside_table[kept++] = arm_vm_outside_table[i];\n'
         '\t\t}\n'
         '\t}\n'
         '\tarm_vm_outside_count = kept;\n'
         '\tif (arm_vm_outside_aperture_count > 0) {\n'
         '\t\tarm_vm_outside_base = arm_vm_outside_apertures[0].base;\n'
         '\t\tarm_vm_outside_end  = arm_vm_outside_apertures[0].end;\n'
         '\t}\n'
         '}'),
        ('temp_ptov_table multi-aperture',
         '\tif (arm_vm_outside_end != 0) {\n'
         '\t\t/* The span of memory outside: translated, mapped page by page when its pages are adopted. */\n'
         '\t\tif (__improbable(ptov_index >= PTOV_TABLE_SIZE)) {\n'
         '\t\t\tpanic("%s: PTOV table limit exceeded by the memory outside the span", __func__);\n'
         '\t\t}\n'
         '\t\ttemp_ptov_table[ptov_index].pa = arm_vm_outside_base;\n'
         '\t\ttemp_ptov_table[ptov_index].va = arm_vm_outside_va;\n'
         '\t\ttemp_ptov_table[ptov_index].len = arm_vm_outside_end - arm_vm_outside_base;\n'
         '\t\t++ptov_index;\n'
         '\t}',
         '\tfor (unsigned int i = 0; i < arm_vm_outside_aperture_count; i++) {\n'
         '\t\t/* Each bounded outside aperture gets its own PTOV entry, mapped page by page when adopted. */\n'
         '\t\tif (__improbable(ptov_index >= PTOV_TABLE_SIZE)) {\n'
         '\t\t\tpanic("%s: PTOV table limit exceeded by the memory outside the span", __func__);\n'
         '\t\t}\n'
         '\t\ttemp_ptov_table[ptov_index].pa = arm_vm_outside_apertures[i].base;\n'
         '\t\ttemp_ptov_table[ptov_index].va = arm_vm_outside_apertures[i].va;\n'
         '\t\ttemp_ptov_table[ptov_index].len = arm_vm_outside_apertures[i].end - arm_vm_outside_apertures[i].base;\n'
         '\t\t++ptov_index;\n'
         '\t}'),
        ('arm_vm_outside_va multi-aperture',
         va_anchor,
         '\tarm_vm_outside_init();\n'
         '\tif (arm_vm_outside_aperture_count != 0) {\n'
         '\t\tvm_map_address_t cursor = (gVirtBase & ~((vm_map_address_t)ARM_TT_L1_OFFMASK)) - ((vm_map_address_t)4 << 30);\n'
         '\t\tfor (unsigned int i = 0; i < arm_vm_outside_aperture_count; i++) {\n'
         '\t\t\tconst vm_map_size_t length = arm_vm_outside_apertures[i].end - arm_vm_outside_apertures[i].base;\n'
         '#if defined(__ARM_16K_PG__) && __ARM_16K_PG__\n'
         '\t\t\tconst vm_map_address_t va = cursor - ROUND_TWIG(length);\n'
         '#else\n'
         '\t\t\tconst vm_map_address_t va = cursor - ROUND_L1(length);\n'
         '#endif\n'
         '\t\t\tif (va < VM_MIN_KERNEL_AND_KEXT_ADDRESS + ((vm_map_address_t)4 << 30) || va >= cursor) {\n'
         '\t\t\t\tpanic("%s: no addresses below the static region for outside aperture %u", __func__, i);\n'
         '\t\t\t}\n'
         '\t\t\tarm_vm_outside_apertures[i].va = va;\n'
         '\t\t\tarm_vm_outside_apertures[i].va_end = va + length;\n'
         '\t\t\tcursor = va;\n'
         '\t\t}\n'
         '\t\tarm_vm_outside_va = arm_vm_outside_apertures[0].va;\n'
         '\t\tarm_vm_outside_va_end = arm_vm_outside_apertures[0].va_end;\n'
         '\t}'),
    ])

    # 3. osfmk/arm/pmap/pmap_data.c
    patch_file(xnu, 'osfmk/arm/pmap/pmap_data.c', [
        ('outside_pages sum across apertures',
         '\textern pmap_paddr_t arm_vm_outside_base, arm_vm_outside_end;\n'
         '\tconst unsigned int outside_pages = (unsigned int)atop(arm_vm_outside_end - arm_vm_outside_base);\n'
         '\tunsigned int npages = (unsigned int)atop(mem_size) + outside_pages;\n'
         '\tconst vm_size_t outside_valid_size = ((outside_pages + 63) / 64) * sizeof(uint64_t);',
         '\tstruct arm_vm_outside_aperture { pmap_paddr_t base; pmap_paddr_t end; vm_map_address_t va; vm_map_address_t va_end; };\n'
         '\textern struct arm_vm_outside_aperture arm_vm_outside_apertures[VM_OUTSIDE_APERTURES];\n'
         '\textern unsigned int arm_vm_outside_aperture_count;\n'
         '\tunsigned int outside_pages = 0;\n'
         '\tvm_size_t outside_valid_size = 0;\n'
         '\tfor (unsigned int i = 0; i < arm_vm_outside_aperture_count; i++) {\n'
         '\t\tconst unsigned int ap_pages = (unsigned int)atop(arm_vm_outside_apertures[i].end - arm_vm_outside_apertures[i].base);\n'
         '\t\toutside_pages += ap_pages;\n'
         '\t\toutside_valid_size += ((ap_pages + 63) / 64) * sizeof(uint64_t);\n'
         '\t}\n'
         '\tunsigned int npages = (unsigned int)atop(mem_size) + outside_pages;'),
        ('outside_valid per-aperture layout',
         '\tif (outside_pages != 0) {\n'
         '\t\tvm_outside_valid = (uint64_t *)phystokv(avail_start);\n'
         '\t\tvm_outside_first_phys = arm_vm_outside_base;\n'
         '\t\tvm_outside_last_phys = arm_vm_outside_end;\n'
         '\t\tvm_outside_first_index = (unsigned int)atop(mem_size);\n'
         '\t}\n'
         '\tavail_start = PMAP_ALIGN(avail_start + outside_valid_size, __alignof(pmap_io_range_t));',
         '\tif (outside_pages != 0) {\n'
         '\t\tunsigned int next_index = (unsigned int)atop(mem_size);\n'
         '\t\tuint64_t *bitmap = (uint64_t *)phystokv(avail_start);\n'
         '\t\tvm_outside_aperture_count = arm_vm_outside_aperture_count;\n'
         '\t\tvm_outside_first_index = next_index;\n'
         '\t\tfor (unsigned int i = 0; i < arm_vm_outside_aperture_count; i++) {\n'
         '\t\t\tconst pmap_paddr_t ap_base = arm_vm_outside_apertures[i].base;\n'
         '\t\t\tconst pmap_paddr_t ap_end = arm_vm_outside_apertures[i].end;\n'
         '\t\t\tconst unsigned int ap_pages = (unsigned int)atop(ap_end - ap_base);\n'
         '\t\t\tconst unsigned int ap_words = (ap_pages + 63) / 64;\n'
         '\t\t\tvm_outside_apertures[i].first_phys = ap_base;\n'
         '\t\t\tvm_outside_apertures[i].last_phys = ap_end;\n'
         '\t\t\tvm_outside_apertures[i].first_index = next_index;\n'
         '\t\t\tvm_outside_apertures[i].valid = bitmap;\n'
         '\t\t\tnext_index += ap_pages;\n'
         '\t\t\tbitmap += ap_words;\n'
         '\t\t}\n'
         '\t\tvm_outside_first_phys = vm_outside_apertures[0].first_phys;\n'
         '\t\tvm_outside_last_phys = vm_outside_apertures[0].last_phys;\n'
         '\t\tvm_outside_valid = vm_outside_apertures[0].valid;\n'
         '\t}\n'
         '\tavail_start = PMAP_ALIGN(avail_start + outside_valid_size, __alignof(pmap_io_range_t));'),
    ])

    # 4. osfmk/arm/pmap/pmap.c
    patch_file(xnu, 'osfmk/arm/pmap/pmap.c', [
        ('define aperture globals',
         'SECURITY_READ_ONLY_LATE(pmap_paddr_t)   vm_outside_first_phys = (pmap_paddr_t) 0;\n'
         'SECURITY_READ_ONLY_LATE(pmap_paddr_t)   vm_outside_last_phys = (pmap_paddr_t) 0;\n'
         'SECURITY_READ_ONLY_LATE(unsigned int)   vm_outside_first_index = UINT_MAX;\n'
         'SECURITY_READ_ONLY_LATE(uint64_t *)     vm_outside_valid = NULL;',
         'SECURITY_READ_ONLY_LATE(struct vm_outside_aperture) vm_outside_apertures[VM_OUTSIDE_APERTURES];\n'
         'SECURITY_READ_ONLY_LATE(unsigned int)   vm_outside_aperture_count = 0;\n'
         'SECURITY_READ_ONLY_LATE(pmap_paddr_t)   vm_outside_first_phys = (pmap_paddr_t) 0;\n'
         'SECURITY_READ_ONLY_LATE(pmap_paddr_t)   vm_outside_last_phys = (pmap_paddr_t) 0;\n'
         'SECURITY_READ_ONLY_LATE(unsigned int)   vm_outside_first_index = UINT_MAX;\n'
         'SECURITY_READ_ONLY_LATE(uint64_t *)     vm_outside_valid = NULL;'),
        ('pmap_object size sum',
         '\t_vm_object_allocate(mem_size + (vm_outside_last_phys - vm_outside_first_phys), pmap_object, VM_MAP_SERIAL_SPECIAL);',
         '\tvm_size_t outside_span_bytes = 0;\n'
         '\tfor (unsigned int i = 0; i < vm_outside_aperture_count; i++) {\n'
         '\t\toutside_span_bytes += (vm_outside_apertures[i].last_phys - vm_outside_apertures[i].first_phys);\n'
         '\t}\n'
         '\t_vm_object_allocate(mem_size + outside_span_bytes, pmap_object, VM_MAP_SERIAL_SPECIAL);'),
        ('aperture removal panic guard',
         '\textern const vm_map_address_t arm_vm_outside_va, arm_vm_outside_va_end;\n'
         '\tif (__improbable((pmap == kernel_pmap) && (va >= arm_vm_outside_va) && (va < arm_vm_outside_va_end))) {\n'
         '\t\tpanic("%s: attempt to remove mappings from the physical aperture for va: %p", __func__, (const void *) va);\n'
         '\t}',
         '\tstruct arm_vm_outside_aperture { pmap_paddr_t base; pmap_paddr_t end; vm_map_address_t va; vm_map_address_t va_end; };\n'
         '\textern struct arm_vm_outside_aperture arm_vm_outside_apertures[VM_OUTSIDE_APERTURES];\n'
         '\textern unsigned int arm_vm_outside_aperture_count;\n'
         '\tif (__improbable(pmap == kernel_pmap)) {\n'
         '\t\tfor (unsigned int i = 0; i < arm_vm_outside_aperture_count; i++) {\n'
         '\t\t\tif ((va >= arm_vm_outside_apertures[i].va) && (va < arm_vm_outside_apertures[i].va_end)) {\n'
         '\t\t\t\tpanic("%s: attempt to remove mappings from the physical aperture for va: %p", __func__, (const void *) va);\n'
         '\t\t\t}\n'
         '\t\t}\n'
         '\t}'),
        ('pmap_has_managed_page above and below',
         '\tif (ptoa(last) < vm_first_phys) {\n'
         '\t\t/* Below the span only the adopted pages of the memory outside it are managed. */\n'
         '\t\tfor (ppnum_t pn = first; pn <= last; pn++) {\n'
         '\t\t\tif (ptoa(pn) >= vm_outside_last_phys) {\n'
         '\t\t\t\tbreak;\n'
         '\t\t\t}\n'
         '\t\t\tif (pa_valid(ptoa(pn))) {\n'
         '\t\t\t\treturn TRUE;\n'
         '\t\t\t}\n'
         '\t\t}\n'
         '\t\treturn FALSE;\n'
         '\t}',
         '\t/* Check both below vm_first_phys and above vm_last_phys across all adopted apertures. */\n'
         '\tif (ptoa(last) < vm_first_phys) {\n'
         '\t\tfor (ppnum_t pn = first; pn <= last; pn++) {\n'
         '\t\t\tif (pa_valid(ptoa(pn))) {\n'
         '\t\t\t\treturn TRUE;\n'
         '\t\t\t}\n'
         '\t\t}\n'
         '\t\treturn FALSE;\n'
         '\t}'),
        ('pmap_adopt_outside_page multi-aperture',
         '\tif ((pa < vm_outside_first_phys) || (pa >= vm_outside_last_phys)) {\n'
         '\t\treturn KERN_INVALID_ARGUMENT;\n'
         '\t}\n'
         '\tconst unsigned int page = (unsigned int)atop(pa - vm_outside_first_phys);\n'
         '\tconst uint64_t bit = 1ULL << (page % 64);\n'
         '\tif (os_atomic_load(&vm_outside_valid[page / 64], relaxed) & bit) {\n'
         '\t\treturn KERN_ALREADY_IN_SET;\n'
         '\t}',
         '\tstruct vm_outside_aperture *ap = NULL;\n'
         '\tfor (unsigned int i = 0; i < vm_outside_aperture_count; i++) {\n'
         '\t\tif ((pa >= vm_outside_apertures[i].first_phys) && (pa < vm_outside_apertures[i].last_phys)) {\n'
         '\t\t\tap = &vm_outside_apertures[i];\n'
         '\t\t\tbreak;\n'
         '\t\t}\n'
         '\t}\n'
         '\tif (ap == NULL) {\n'
         '\t\treturn KERN_INVALID_ARGUMENT;\n'
         '\t}\n'
         '\tconst unsigned int page = (unsigned int)atop(pa - ap->first_phys);\n'
         '\tconst uint64_t bit = 1ULL << (page % 64);\n'
         '\tif (os_atomic_load(&ap->valid[page / 64], relaxed) & bit) {\n'
         '\t\treturn KERN_ALREADY_IN_SET;\n'
         '\t}'),
        ('pmap_adopt_outside_page mark bit',
         '\tos_atomic_or(&vm_outside_valid[page / 64], bit, release);',
         '\tos_atomic_or(&ap->valid[page / 64], bit, release);'),
    ])
    # Also allow pmap_has_managed_page() to report adopted pages above vm_last_phys.
    pmap_c = xnu / 'osfmk/arm/pmap/pmap.c'
    pmap_s = pmap_c.read_text(encoding='utf-8')
    pmap_s_new, n_hi = re.subn(
        r'(\tpmap_paddr_t[^\n]*\n|\t)(if \(ptoa\(first\) >= vm_last_phys\) \{\n\t\treturn FALSE;\n\t\})',
        r'\1if (ptoa(first) >= vm_last_phys) {\n'
        r'\t\tfor (ppnum_t pn = first; pn <= last; pn++) {\n'
        r'\t\t\tif (pa_valid(ptoa(pn))) {\n'
        r'\t\t\t\treturn TRUE;\n'
        r'\t\t\t}\n'
        r'\t\t}\n'
        r'\t\treturn FALSE;\n'
        r'\t}',
        pmap_s,
        count=1,
    )
    if n_hi == 1:
        pmap_c.write_text(pmap_s_new, encoding='utf-8')
        print('Patched osfmk/arm/pmap/pmap.c (pmap_has_managed_page upper bound)')
    else:
        print('NOTE: pmap_has_managed_page upper-bound line not matched directly (check real XNU context)')

    # 5. osfmk/arm64/sleh.c
    patch_file(xnu, 'osfmk/arm64/sleh.c', [
        ('sleh fault panic guard multi-aperture',
         '\t\textern const vm_map_address_t arm_vm_outside_va, arm_vm_outside_va_end;\n'
         '\t\tif (__improbable(fault_addr >= arm_vm_outside_va) && (fault_addr < arm_vm_outside_va_end)) {\n'
         '\t\t\tpanic_with_thread_kernel_state("Unexpected fault in kernel physical aperture (memory outside)", state);\n'
         '\t\t}',
         '\t\tstruct arm_vm_outside_aperture { pmap_paddr_t base; pmap_paddr_t end; vm_map_address_t va; vm_map_address_t va_end; };\n'
         '\t\textern struct arm_vm_outside_aperture arm_vm_outside_apertures[3];\n'
         '\t\textern unsigned int arm_vm_outside_aperture_count;\n'
         '\t\tfor (unsigned int i = 0; i < arm_vm_outside_aperture_count; i++) {\n'
         '\t\t\tif (__improbable(fault_addr >= arm_vm_outside_apertures[i].va && fault_addr < arm_vm_outside_apertures[i].va_end)) {\n'
         '\t\t\t\tpanic_with_thread_kernel_state("Unexpected fault in kernel physical aperture (memory outside)", state);\n'
         '\t\t\t}\n'
         '\t\t}'),
    ])


if __name__ == '__main__':
    if len(sys.argv) != 2:
        raise SystemExit(f'usage: {sys.argv[0]} <xnu-work-dir>')
    apply(pathlib.Path(sys.argv[1]))
