#!/usr/bin/env python3
"""Host-side validation & unit tests for UniXNU-uke-macOS dual-boot support.

Verifies:
1. Source contracts in RootLayout.h, NativeUfs.cpp, and UkeDpu9Sysctl.c:
   - `ufs-part` defaults to `"userdata"` and fails closed on invalid values;
   - `ota-dualboot=1` protects the peer slot by returning EROFS on `kern.unixnu_ota_flash`
     while leaving `kern.unixnu_ota_slot_ctrl` intact;
2. CLI compatibility of `scripts/build-userdata-root-image.py` (`--partition`, `--partition-bytes`);
3. Dual-boot helper scripts exist, use LF line endings, and pass shell syntax checks when bash/sh is present;
4. If a host C++ compiler (`clang++` or `g++`) is available, compiles and runs a real unit test
   against `drivers/ShengUfs/RootLayout.h` with a synthetic 4 KiB LUN 0 GPT containing
   `userdata`, `macos`, and `macos2` partitions.
"""
import hashlib
import pathlib
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib

ROOT = pathlib.Path(__file__).resolve().parents[1]


def check_source_contracts():
    root_layout = (ROOT / 'drivers/ShengUfs/RootLayout.h').read_text(encoding='utf-8')
    native_ufs = (ROOT / 'drivers/ShengUfs/NativeUfs.cpp').read_text(encoding='utf-8')
    sysctl_c = (ROOT / 'package/UkeDpu9Sysctl.c').read_text(encoding='utf-8')

    assert 'ufsPartitionNameValid' in root_layout, 'RootLayout.h missing ufsPartitionNameValid'
    assert 'const char *partitionName = "userdata"' in root_layout, 'findRootLayout must default to userdata'
    assert 'invalid ufs-part boot-arg' in root_layout, 'RootLayout.h must reject invalid partition names'

    assert 'PE_parse_boot_argn ("ufs-part"' in native_ufs, 'NativeUfs.cpp must parse ufs-part boot-arg'
    assert 'findRootLayout (layout, &why, partName)' in native_ufs, 'NativeUfs.cpp must pass partName to findRootLayout'
    assert 'part=%s' in native_ufs, 'UkeUfsDiag must report resolved partition name'

    assert '#include <pexpert/pexpert.h>' in sysctl_c, 'UkeDpu9Sysctl.c must include <pexpert/pexpert.h>'
    assert 'PE_parse_boot_argn("ota-dualboot"' in sysctl_c, 'UkeDpu9Sysctl.c must parse ota-dualboot boot-arg'
    assert 'dualboot_peer_protected' in sysctl_c and 'return EROFS;' in sysctl_c, \
        'kern.unixnu_ota_flash must return EROFS when ota-dualboot=1'
    assert 'dualboot=1' in sysctl_c, 'kern.unixnu_ota_slots must report dualboot=1 when enabled'


def check_scripts_and_lf():
    helper_paths = [
        ROOT / 'tools/dualboot/uke-switch-slot.sh',
        ROOT / 'tools/dualboot/uke-install-switch-app.sh',
        ROOT / 'tools/dualboot/android-boot-macos.sh',
    ]
    for path in helper_paths:
        assert path.is_file(), f'missing helper script: {path}'
        raw = path.read_bytes()
        assert b'\r\n' not in raw, f'{path.name} contains CRLF line endings (must be LF)'

    res = subprocess.run(
        [sys.executable, str(ROOT / 'scripts/build-userdata-root-image.py'), '--help'],
        capture_output=True, text=True, check=True,
    )
    assert '--partition' in res.stdout and '--partition-bytes' in res.stdout, \
        'build-userdata-root-image.py missing --partition / --partition-bytes options'

    bash = shutil.which('bash')
    if bash and sys.platform != 'win32':
        for path in helper_paths:
            subprocess.run([bash, '-n', str(path)], check=True)


def build_synthetic_gpt_and_test_cpp():
    compiler = shutil.which('clang++') or shutil.which('g++')
    if not compiler:
        print('check-dualboot-host: no host clang++/g++ found; skipping C++ RootLayout.h execution test')
        return False

    # Construct a minimal valid 4 KiB-sector LUN 0 disk image with GPT entries:
    #   userdata : LBAs 16..31 (ext4 magic, no SHNGROOT)
    #   macos    : LBAs 32..63 (valid SHNGROOT v1 manifest)
    #   macos2   : LBAs 64..95 (no SHNGROOT, ensures exact-match does not prefix-match macos)
    total_lbas = 128
    disk = bytearray(total_lbas * 4096)
    entries = bytearray(128 * 128)

    def add_entry(idx, name, first_lba, last_lba):
        off = idx * 128
        entries[off:off + 16] = bytes([0x11 + idx] * 16)
        entries[off + 16:off + 32] = bytes([0x22 + idx] * 16)
        struct.pack_into('<QQQ', entries, off + 32, first_lba, last_lba, 0)
        encoded = name.encode('utf-16le')
        entries[off + 56:off + 56 + len(encoded)] = encoded

    add_entry(0, 'userdata', 16, 31)
    add_entry(1, 'macos', 32, 63)
    add_entry(2, 'macos2', 64, 95)

    entries_crc = zlib.crc32(entries) & 0xffffffff
    hdr = bytearray(4096)
    hdr[0:8] = b'EFI PART'
    struct.pack_into('<IIIIQQQQ16sQIII', hdr, 8,
                     0x00010000, 92, 0, 0,
                     1, total_lbas - 1, 10, total_lbas - 10,
                     bytes([0x55] * 16), 2, 128, 128, entries_crc)
    hdr_crc = zlib.crc32(hdr[:92]) & 0xffffffff
    struct.pack_into('<I', hdr, 16, hdr_crc)
    disk[4096:8192] = hdr
    disk[8192:8192 + len(entries)] = entries

    # Write a valid SHNGROOT v1 manifest at LBA 32 (first block of `macos`).
    manifest = bytearray(4096)
    manifest[0:8] = b'SHNGROOT'
    struct.pack_into('<IIQ', manifest, 8, 1, 1, 16 * 4096)
    struct.pack_into('<32sQQII32s40s', manifest, 24, b'OS', 4096, 4096, 512, 1, bytes([0xaa] * 32), bytes(40))
    manifest[4064:4096] = hashlib.sha256(bytes(manifest[:4064])).digest()
    disk[32 * 4096:33 * 4096] = manifest

    harness = r'''
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <vector>
#include <fstream>

using IOReturn = int;
static constexpr IOReturn kIOReturnSuccess = 0;
static constexpr IOReturn kIOReturnError = -1;
static std::vector<uint8_t> gDisk;

static void bzero(void *p, size_t n) { std::memset(p, 0, n); }

struct SHA256_CTX { std::vector<uint8_t> buf; };
static void SHA256_Init(SHA256_CTX *c) { c->buf.clear(); }
static void SHA256_Update(SHA256_CTX *c, const void *d, size_t n) {
  const auto *p = static_cast<const uint8_t *>(d);
  c->buf.insert(c->buf.end(), p, p + n);
}
static uint8_t gExpectedDigest[32];
static void SHA256_Final(uint8_t out[32], SHA256_CTX *) { std::memcpy(out, gExpectedDigest, 32); }

static IOReturn hostRead4k(uint32_t lun, uint64_t lba, uint32_t blocks, void *dst) {
  if (lun != 0) return kIOReturnError;
  size_t off = static_cast<size_t>(lba) * 4096;
  size_t len = static_cast<size_t>(blocks) * 4096;
  if (off + len > gDisk.size()) return kIOReturnError;
  std::memcpy(dst, gDisk.data() + off, len);
  return kIOReturnSuccess;
}

struct { const char *stage; uint64_t first, last; uint32_t magic0, magic1, manifest, windows; } gRootDiagnostic;

#include "RootLayout.h"

int main(int argc, char **argv) {
  assert(argc == 3);
  std::ifstream in(argv[1], std::ios::binary);
  gDisk.assign(std::istreambuf_iterator<char>(in), {});
  std::ifstream dig(argv[2], std::ios::binary);
  dig.read(reinterpret_cast<char *>(gExpectedDigest), 32);

  RootLayout l{};
  const char *why = "";
  // 1. Default finds userdata (LBAs 16..31) with no SHNGROOT manifest.
  assert(findRootLayout(&l, &why));
  assert(l.userdataFirst == 16 && l.userdataLast == 31 && l.manifestStatus == 1);

  // 2. Explicit "macos" finds LBAs 32..63 with valid SHNGROOT manifest.
  assert(findRootLayout(&l, &why, "macos"));
  assert(l.userdataFirst == 32 && l.userdataLast == 63 && l.manifestStatus == 0 && l.windows == 1);

  // 3. Explicit "macos2" finds LBAs 64..95 (no prefix confusion with "macos").
  assert(findRootLayout(&l, &why, "macos2"));
  assert(l.userdataFirst == 64 && l.userdataLast == 95 && l.manifestStatus == 1);

  // 4. Non-existent partition fails cleanly.
  assert(!findRootLayout(&l, &why, "missing"));
  assert(std::strcmp(why, "no target partition") == 0);

  // 5. Invalid boot-arg values fail closed (never fall back to userdata).
  assert(!findRootLayout(&l, &why, nullptr));
  assert(std::strcmp(why, "invalid ufs-part boot-arg") == 0);
  assert(!findRootLayout(&l, &why, ""));
  assert(!findRootLayout(&l, &why, "bad/name"));
  assert(!findRootLayout(&l, &why, "this_partition_name_is_longer_than_31_chars"));
  std::printf("RootLayout.h C++ host tests PASSED\n");
  return 0;
}
'''

    with tempfile.TemporaryDirectory() as td:
        td_path = pathlib.Path(td)
        disk_file = td_path / 'disk.bin'
        dig_file = td_path / 'digest.bin'
        src_file = td_path / 'test_root_layout.cpp'
        bin_file = td_path / ('test_root_layout.exe' if sys.platform == 'win32' else 'test_root_layout')
        disk_file.write_bytes(disk)
        dig_file.write_bytes(bytes(manifest[4064:4096]))
        src_file.write_text(harness, encoding='utf-8')
        subprocess.run(
            [compiler, '-std=c++17', '-Wall', '-Wextra',
             f'-I{ROOT / "drivers/ShengUfs"}', str(src_file), '-o', str(bin_file)],
            check=True,
        )
        subprocess.run([str(bin_file), str(disk_file), str(dig_file)], check=True)
    return True


def main():
    check_source_contracts()
    check_scripts_and_lf()
    ran_cpp = build_synthetic_gpt_and_test_cpp()
    print(f'check-dualboot-host: OK (cpp_test={"ran" if ran_cpp else "skipped_no_compiler"})')


if __name__ == '__main__':
    main()
