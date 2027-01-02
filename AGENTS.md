# Agent Guide — `UniXNU-uke-macOS` (Xiaomi Pad 7 / POCO Pad X1 · `uke`, SM7675)

> **Read this file first before editing, building, or dispatching CI.**
> This document is the concise entry point for AI coding agents (Antigravity, Claude Code, Codex, Cursor, etc.) and contributors helping users build, debug, or package native **16 KiB macOS 27.3 (`26C5035r`)** on **Xiaomi Pad 7 / POCO Pad X1 (`uke`, Qualcomm SM7675 / Adreno 732, 8 GB & 12 GB RAM)**.
> Detailed guidance lives in `docs/` — see the routing table in §3.

---

## ⛔ 0. MANDATORY AI AGENT EXECUTION GATES (DO NOT SKIP OR REORDER)

> **Every AI agent MUST enforce all 5 gates in order. Skipping steps causes broken builds, missing Qualcomm firmware, lost userland patches, or getting stuck in Setup Assistant.**

1. **Gate 0 — FORCE PULL LATEST CODE FIRST (NON-NEGOTIABLE)**:
   - Most user-reported issues (8+128 GB UFS 3.1, App Store space error, Apple ID / PR #12 four-piece stack, rotation/Dynamic Island first-install activation, Wi-Fi DHCP) are **already fixed on latest `main`**.
   - **Before any build, edit, or troubleshooting**, sync the local checkout / user's Fork to `TongHuaQWQ/UniXNU-uke-macOS:main` (`git fetch origin && git pull --ff-only origin main`, or `gh repo sync ... --source TongHuaQWQ/UniXNU-uke-macOS --branch main --force`) and **print the resulting commit hash** to the user. Do NOT proceed on stale code.
2. **Gate 1 — Route to the Exact Build Guide (Prefer GitHub Actions Pure Linux CI)**:
   - 🌟 **Primary (99% of users, ~8 min, zero local Mac/toolchain)**: [`docs/build/BUILD-GITHUB-ACTIONS.md`](docs/build/BUILD-GITHUB-ACTIONS.md) — Ubuntu Linux cloud build (`build-kernel-linux.yml`) with automatic CN Xiaomi CDN firmware streaming.
   - **Windows WSL2 local build**: [`docs/build/BUILD-WSL.md`](docs/build/BUILD-WSL.md).
   - **macOS (Xcode) local build**: [`docs/build/BUILD-MACOS-LOCAL.md`](docs/build/BUILD-MACOS-LOCAL.md) (replaces legacy 4 KiB `docs/build/MACOS-BUILD.md`).
3. **Gate 2 — Local Qualcomm Firmware Extraction MUST Match Actions**:
   - NEVER improvise or skip firmware blobs. Run `python3 scripts/fetch-xiaomi-firmware.py --rom cn --partitions bluetooth,modem,vendor,odm --out .cache/firmware` (MUST use `--rom cn` `OS2.0.8.0.VOZCNXM` for `nanosic/MCU_Upgrade.bin` + CN `devauth` TA), copy `.cache/firmware/uke-gpu` to `../UniXNU/.cache/firmware/uke-gpu`, and run `drivers/Ath12kWifi/tools/fetch-sources.py` + `drivers/QcomIris/tools/fetch-sources.py`.
4. **Gate 3 — Skip First-Boot Setup Assistant & ASK User for Locale / Timezone / Admin Password**:
   - Never leave a user stuck on macOS Setup Assistant. **Before configuring**, the AI MUST explicitly ask the user for: **(a) Admin password**, **(b) Timezone** (e.g. `Asia/Shanghai`), and **(c) Locale / Language** (e.g. `zh_CN`).
   - Then write `/private/var/db/.AppleSetupDone` + `com.apple.SetupAssistant` skip keys, apply `systemsetup -settimezone`, `AppleLocale`/`AppleLanguages`, `dscl . -passwd /Users/unixnu "<PASS>"`, and `SecureToken` fix (exact commands in [`docs/build/BUILD-GITHUB-ACTIONS.md` Step 3](docs/build/BUILD-GITHUB-ACTIONS.md)).
5. **Gate 4 — Mandatory Companion Apps (`UniXNU Updater` + `UniXNU Doctor`), Userland Component Install & Safari/AppCryptex Check**:
   - Flashing `boot.img` + `vendor_boot.img` **NEVER** installs userland components.
   - After first boot and every update, you **MUST**:
     1. Run `sudo python3 scripts/install-userland-components.py --apply`, then `python3 scripts/check-userland-components.py --strict` until it exits `0` (verifies files AND `launchctl print system/<label>`). See [`docs/build/USERLAND-COMPONENTS.md`](docs/build/USERLAND-COMPONENTS.md).
     2. Install **`UniXNU Updater.app`** (`https://github.com/TongHuaQWQ/UniXNU-Updater/releases`) into `/Applications/` (for the AppleAuthStore stack & future wireless OTA).
     3. Install **`UniXNU Doctor.app`** (`https://github.com/TongHuaQWQ/UniXNU-Doctor/releases` — or let `UniXNU Updater` auto-install it) into `/Applications/`, then run `"/Applications/UniXNU Doctor.app/Contents/MacOS/UniXNUDoctor" --cli` to verify all 20 items (Qualcomm blobs, loaded daemons, **Safari / `AppCryptex`** at `/System/Volumes/Preboot/Cryptexes/App`).

---

## 1. Project Overview & Key Directories

`UniXNU-uke-macOS` is a **Format-2 UniXNU device repository** for `uke`:

- **Kernel & OS**: Native **16 KiB** ARM64 XNU (`__ARM_16K_PG__=1`, `hw.pagesize=16384`, 32 KiB kernel stacks) running macOS 27.3 (`26C5035r`, profile `macos-27.3-uke`, defconfig `uke-macos_defconfig`).
- **Core Builder**: `TongHuaQWQ/UniXNU` (branch `macos`) — carries the `macos-27.3-uke` OS profile and xnu-12377 base series.
- **SoC Layer**: `Allenwdk/UniXNU-sm7675-common` (pinned in `feeds.toml`, checked out as sibling `../UniXNU-sm7675-common`).
- **GPU Metal Frontend (Decoupled)**: `TongHuaQWQ/NativeMetal` (branch `pr/adreno-732-support` @ `7035cd1`, pinned in `feeds.toml`, paired with `patches/mesa/0001-ir3-spill-sparse-next-use-distance.patch`) — builds `NativeAdrenoMetalV2.bundle` independently from XNU.
- **On-Device Updater**: [`TongHuaQWQ/UniXNU-Updater`](https://github.com/TongHuaQWQ/UniXNU-Updater) — native AppKit app that detects 8/12 GB RAM, syncs the user's Fork, dispatches CI, downloads artifacts, and handles on-device updates/rollback.

**SKU compatibility (one universal kernel & UEFI — never fork per SKU):**

- RAM: **8 GB primary**, 12 GB auto-compatible — see [`docs/build/MEMORY-8G-12G.md`](docs/build/MEMORY-8G-12G.md).
- Storage: **8+256 GB UFS 4.0 primary**, 8+128 GB UFS 3.1 auto-compatible (use an **80 GiB** Data seed on 128 GB) — see [`docs/build/STORAGE-128GB-UFS31.md`](docs/build/STORAGE-128GB-UFS31.md).

| Path | Role |
| --- | --- |
| `board.toml` | Format-2 board contract: `macos-27.3-uke` profile, `[components]`, `[kernel] archives`, `[gpu]` A732 table, `[kernel.prelink]` 67-root closure, `[payload]` & `[adt]` |
| `feeds.toml` | Pinned Git / local overrides for SoC (`sm7675`), `NativeMetal`, `Adreno740`, `GopFramebuffer`, `QcomIris`, `Ath12kWifi`, `QcaBluetooth`, `ArmSmmu4K`, `ShengUfs`, `XnuPrelink` |
| `configs/uke-macos_defconfig` | Production macOS 27.3 defconfig (`CONFIG_XNU_BUILD_ARCHIVES=y`) |
| `patches/xnu/series` | Ordered XNU patch series applied by both `validate` CI and `./unixnu tree` (includes `patches/xnu-12377/` and `patches/exp-16k/`) |
| `package/`, `drivers/`, `kits/` | Board-side probes/drivers and local board overrides (see `feeds.toml` for pinned overrides) |
| `scripts/` | Build & verification scripts (`build-nativemetal-v2.py`, `rust-pac-rewrite.py`, `check-patch-copies.py`, `check-16k-contract.py`, …) |
| `.github/workflows/` | `ci.yml` (`validate`), `build-kernel-linux.yml`, `build-kernel-min.yml`, `build-nativemetal-v2.yml`, `build-apple-auth-store.yml`, `build-uefi.yml`, `build-data-seed.yml`, `fetch-xiaomi-firmware.yml` |
| `proprietary-files.txt` | SHA-256 manifest of device firmware blobs (kept locally in `.cache/firmware/`, NEVER committed) |
| `userland-components.json` | Machine-readable on-device userland component registry (checked by `scripts/check-userland-components.py`) |

---

## 2. Hard Rules (NEVER Violate)

1. **No Proprietary Assets or Secrets in Git**:
   - NEVER commit Apple IPSW / KDK / trust cache / Data seed, Qualcomm signed firmware binaries (`.mbn`, `.fw`, `.bin`), PAT tokens, SSH keys, OTA private keys (`uxedpriv1:...`), or personal `unique-chip-id`.
   - NEVER add `com.apple.driver.FairPlayIOKit`, `amfi_get_out_of_my_way=1`, or non-zero `lp-sip0` to public `board.toml`.
2. **Preserve Runtime ABI Naming & Pinned Overrides**:
   - Do not rename runtime source filenames, IOKit classes, exported symbols, bundle IDs, or protocol IDs.
   - Keep `kits/ArmSmmu4K`, `drivers/QcaBluetooth`, `drivers/Adreno740`, `drivers/QcomIris`, `drivers/Ath12kWifi` synced with `feeds.toml` (board-upgraded overrides must use `local = "..."`).
3. **Strict Evidence Grading**:
   - Distinguish clearly between **CI/compile passed**, **binary audited**, and **real-hardware verified**. Never claim hardware verification without device evidence.
4. **Always Validate Locally Before Pushing**:
   ```sh
   python3 scripts/check-patch-copies.py
   python3 -c "import pathlib,tomllib,yaml; [yaml.safe_load(p.read_text()) for p in pathlib.Path('.github/workflows').glob('*.yml')]; tomllib.loads(pathlib.Path('board.toml').read_text()); tomllib.loads(pathlib.Path('feeds.toml').read_text()); print('OK')"
   find scripts -name '*.py' -print0 | xargs -0 python3 -m py_compile
   ```
5. **OTA / Catalog Integrity**:
   - Editing `ota-catalog.json` or `ota-changelog.json` REQUIRES re-signing both `.sig` files before pushing; never commit private keys; never publish NPU/ANE or untrusted experimental components to public `ota-changelog.json`. Full rules: [`docs/build/OTA-MAINTENANCE.md`](docs/build/OTA-MAINTENANCE.md).

---

## 3. Where Everything Lives (Docs Index)

| Task / Topic | Read this |
| --- | --- |
| Cloud CI build & dispatch (default) | [`docs/build/BUILD-GITHUB-ACTIONS.md`](docs/build/BUILD-GITHUB-ACTIONS.md) |
| Local build on Windows/WSL2 | [`docs/build/BUILD-WSL.md`](docs/build/BUILD-WSL.md) |
| Local build on macOS (Xcode) | [`docs/build/BUILD-MACOS-LOCAL.md`](docs/build/BUILD-MACOS-LOCAL.md) |
| Full first-time install (Android → macOS) | [`docs/build/FIRST-INSTALL.md`](docs/build/FIRST-INSTALL.md) |
| Repack `kernel.macho` into `vendor_boot.img` | [`docs/build/VENDOR-BOOT-REPACK.md`](docs/build/VENDOR-BOOT-REPACK.md) |
| 8 GB / 12 GB memory architecture | [`docs/build/MEMORY-8G-12G.md`](docs/build/MEMORY-8G-12G.md) |
| 8+128 GB UFS 3.1 storage compatibility | [`docs/build/STORAGE-128GB-UFS31.md`](docs/build/STORAGE-128GB-UFS31.md) |
| Userland components (check/repair) | [`docs/build/USERLAND-COMPONENTS.md`](docs/build/USERLAND-COMPONENTS.md) |
| AppleAuthStore & macOS 27.3 userland config | [`docs/build/APPLE-AUTH-STORE.md`](docs/build/APPLE-AUTH-STORE.md) |
| OTA, Ed25519 signing, component versioning | [`docs/build/OTA-MAINTENANCE.md`](docs/build/OTA-MAINTENANCE.md) |
| Known pitfalls (ld64, Mesa, runner queue, logs) | [`docs/build/PITFALLS.md`](docs/build/PITFALLS.md) |
| Log capture from recovery (`UkeLastLog`) | [`docs/RECOVERY-LOG.md`](docs/RECOVERY-LOG.md) |
