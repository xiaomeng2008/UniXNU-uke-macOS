# 把 `kernel.macho` 合并进 `vendor_boot.img` 并刷入

公共 CI（`uke-kernel-min-linux` / `uke-kernel-min`）刻意只输出干净的裸 `kernel.macho`（不含私有 `unique-chip-id`、`vroot` 或 `scratch-data.img`）。有两种方式把它合并成可刷写的 `vendor_boot.img`。

## 方式一 —— 平板端无线原地重包（推荐，无需 PC / fastboot）

1. 在平板上安装 [`UniXNU Updater.app`](https://github.com/TongHuaQWQ/UniXNU-Updater)（`>= v0.3.5` / `d271baa`）。
2. 在 Settings 中选择工作流 `build-kernel-linux.yml`（或 `build-kernel-min.yml`），并指向你的 Fork。
3. 点击 **Check for Updates → Update**（关闭 Dry-Run）：更新器会自动导出当前槽的 `vendor_boot`，修补 `com.apple.kernel` corecrypto FIPS POST `HMAC-SHA256`，把 `kernel.macho` LZMA 压缩成 `EFI/UniXNU/Payloads/kernel.macho.lzma`（保留设备的 `adt`、`vroot`、`gpuaddon`、`scratch-data.img` 以及持久化的 `trust-registry.json` CDHash），写入备用槽，全量读回校验 SHA-256，并原子切换 A/B 槽。

## 方式二 —— 宿主机从现有可启动 `vendor_boot.img` 重包 + fastboot

用平板上任何一份可启动的 `vendor_boot_base.img`（保留 `adt`、`vroot`、`trustcache`、`gpuaddon`、`scratch-data.img`），只替换 `EFI/UniXNU/Payloads/kernel.macho.lzma`（同时修好 FIPS HMAC），然后刷入备用槽：

```sh
python3 - <<'PY' /path/to/vendor_boot_base.img /path/to/kernel.macho /path/to/vendor_boot_new.img
import hmac, lzma, os, shutil, struct, subprocess, sys, tempfile

vb_in, k_in, vb_out = sys.argv[1:4]
with open(vb_in, "rb") as f:
    hdr = f.read(4096)
magic, ver, ps, _, _, vram_sz = struct.unpack_from("<8sIIIII", hdr, 0)
assert magic == b"VNDRBOOT" and ver == 4 and ps == 4096, "Not a VNDRBOOT v4 image"
hdr_sz = struct.unpack_from("<I", hdr, 2096)[0]
ram_off = ((hdr_sz + ps - 1) // ps) * ps

# 1. Recompute com.apple.kernel corecrypto FIPS POST HMAC-SHA256 (__fips_hmacs)
kdata = bytearray(open(k_in, "rb").read())
mg, _, _, kind = struct.unpack_from("<4I", kdata, 0)
khdr = 0
if mg == 0xfeedfacf and kind == 12:
    off = 32
    for _ in range(struct.unpack_from("<I", kdata, 16)[0]):
        c, l = struct.unpack_from("<II", kdata, off)
        if c == 0x80000035:  # LC_FILESET_ENTRY
            no = struct.unpack_from("<I", kdata, off + 24)[0]
            if kdata[off + no : kdata.index(b"\0", off + no)] == b"com.apple.kernel":
                khdr = struct.unpack_from("<Q", kdata, off + 16)[0]
                break
        off += l
if khdr:
    off = khdr + 32
    code = integ = None
    for _ in range(struct.unpack_from("<I", kdata, khdr + 16)[0]):
        c, l = struct.unpack_from("<II", kdata, off)
        if c == 0x19:  # LC_SEGMENT_64
            for i in range(struct.unpack_from("<I", kdata, off + 64)[0]):
                s = off + 72 + i * 80
                sn, sgn, _, ssz, pos = struct.unpack_from("<16s16sQQI", kdata, s)
                sn, sgn = sn.rstrip(b"\0"), sgn.rstrip(b"\0")
                if sn == b"__text" and sgn in (b"__TEXT", b"__TEXT_EXEC") and code is None:
                    code = (pos, ssz)
                if sn == b"__fips_hmacs" and ssz == 32:
                    integ = pos
        off += l
    if code and integ:
        kdata[integ : integ + 32] = hmac.digest(b"\0", kdata[code[0] : code[0] + code[1]], "sha256")

# 2. Compress with LZMA FORMAT_ALONE + explicit 8-byte uncompressed size (DarwinBoot requirement)
k_lzma = bytearray(lzma.compress(bytes(kdata), format=lzma.FORMAT_ALONE, preset=6))
k_lzma[5:13] = struct.pack("<Q", len(kdata))

# 3. Replace EFI/UniXNU/Payloads/kernel.macho.lzma inside the 80 MiB FAT32 payload via mtools
with tempfile.TemporaryDirectory() as td:
    pimg = os.path.join(td, "payload.img")
    klz = os.path.join(td, "kernel.macho.lzma")
    open(klz, "wb").write(k_lzma)
    with open(vb_in, "rb") as fi, open(pimg, "wb") as fo:
        fi.seek(ram_off)
        fo.write(fi.read(vram_sz))
    subprocess.run(["mdel", "-i", pimg, "::EFI/UniXNU/Payloads/kernel.macho"], check=False)
    subprocess.run(["mcopy", "-o", "-i", pimg, klz, "::EFI/UniXNU/Payloads/kernel.macho.lzma"], check=True)
    shutil.copyfile(vb_in, vb_out)
    with open(vb_out, "r+b") as fo, open(pimg, "rb") as fi:
        fo.seek(ram_off)
        fo.write(fi.read(vram_sz))
print(f"[OK] Repacked {vb_out}")
PY
```

然后刷入**备用**槽（例如当前可用槽是 `a` 时刷 `b`，保持可用槽不被覆盖）：

```sh
fastboot flash vendor_boot_b /path/to/vendor_boot_new.img
fastboot --set-active=b
fastboot reboot
```

## 本地构建目录布局（同级 checkout）

```text
~/unixnu-work/
├── UniXNU/                    # git clone -b macos https://github.com/TongHuaQWQ/UniXNU.git
├── UniXNU-uke-macOS/          # git clone https://github.com/TongHuaQWQ/UniXNU-uke-macOS.git
├── UniXNU-sm7675-common/      # git clone https://github.com/Allenwdk/UniXNU-sm7675-common.git (checkout commit in feeds.toml)
├── xnu-linux-toolchain/       # Linux host only: git clone -b feat/macos27-arm64e-vtable-and-toolchain-fixes https://github.com/TongHuaQWQ/xnu-linux-toolchain.git
└── uefi-uke/                  # git clone -b uke https://github.com/TongHuaQWQ/uefi-uke.git
```

本地构建步骤见 [`docs/build/BUILD-WSL.md`](BUILD-WSL.md)（Linux/WSL2）与 [`docs/build/BUILD-MACOS-LOCAL.md`](BUILD-MACOS-LOCAL.md)（macOS/Xcode）。
