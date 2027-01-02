# 端到端首次安装指南（原厂 Android → 原生 16K macOS 27.3）

从原厂 Android 全新安装时按本清单执行（不要跳过第 1 步）。日常更新（已有可启动 macOS 的平板）请直接用平板上的 `UniXNU Updater.app` 走无线 OTA，见 [`docs/build/BUILD-GITHUB-ACTIONS.md`](BUILD-GITHUB-ACTIONS.md) Step 2.1。

## 1. 前置条件与强制原厂备份

- 解锁小米平板 7 / POCO Pad X1（`uke`，SM7675，8 GB / 12 GB，128 GB / 256 GB / 512 GB）的 bootloader。
- 启动 TWRP 或 recovery，至少备份原厂 `boot_a.img` 与 `vendor_boot_a.img`（若需本地提取固件，再备份 `modem` / `bluetooth` / `vendor` / `odm`）。
- **紧急回滚 Android**（只要 `userdata` 没有被清掉给 Android 用，或重刷原厂 ROM，总能恢复）：
  ```sh
  fastboot flash boot_a        /path/to/stock_boot_a.img
  fastboot flash vendor_boot_a /path/to/stock_vendor_boot_a.img
  fastboot --set-active=a
  fastboot reboot
  ```

## 2. 准备四个可刷写产物

通过个人 Fork 上的 GitHub Actions，或在本地用 `./unixnu` 构建：

- **统一 16K UEFI（`boot.img`）**：运行 `build-uefi.yml`（从官方小米 CDN 流式获取 DXE 二进制，产出 8G/12G 统一的 `boot-uke-unified.img`）。
- **16K 内核（`kernel.macho`）**：运行 `build-kernel-linux.yml`（`defconfig=uke-macos_defconfig`，`ram_sku=auto`，约 8 分钟，零 macOS 排队）。
- **GPU 插件（`NativeAdrenoMetalV2.bundle`）**：运行 `build-nativemetal-v2.yml`（`ubuntu-latest` 纯 Linux 构建，产出 `uke-nativemetal-v2`）。
- **Root 与 APFS Data Seed（`userdata`）**：
  - 准备 macOS 27.3（`26C5035r`）root 镜像（`./unixnu userdata -D ../UniXNU-uke-macOS`）与 APFS Data seed：运行 GitHub Actions **`build-data-seed.yml`**（现在运行在 `ubuntu-latest`，无需 macOS runner / `hdiutil`，详见 [`docs/build/BUILD-GITHUB-ACTIONS.md`](BUILD-GITHUB-ACTIONS.md) §4；离线 Mac 也可用 `scripts/make-macos-data-seed.py`）：
    - **256 GB / 512 GB**：`data_gib=192`（`volume_uuid=BB2462E2-040E-4F82-9C69-CACB7A872551`）
    - **8+128 GB**：**必须用 `data_gib=80`**（见 [`docs/build/STORAGE-128GB-UFS31.md`](STORAGE-128GB-UFS31.md)；`192 GiB` 在 128 GB 的 `userdata` 上会被拒绝）
  - 组装初始 `vendor_boot.img`（`./unixnu payload` + `./unixnu bootimg`，包含 `kernel.macho`、`adt`、`vroot`、`gpuaddon`、`trustcache`、`scratch-data.img`）。

## 3. 首次刷机（成对刷 `boot_a` + `vendor_boot_a` + `userdata`）

```sh
fastboot flash boot_a        boot-uke-unified.img
fastboot flash vendor_boot_a vendor_boot_initial.img
fastboot flash userdata      userdata-root.img
fastboot --set-active=a
fastboot reboot
```

- **首次启动**时为初始化 `userdata` 末尾的 `SHNGDATA` APFS Data 存储，在 boot-args 里加入一次 `data-reset=1`，让 macOS 启动到 Setup Assistant / 桌面，然后在后续启动中移除 `data-reset=1`，用户数据才会持久保留。

## 4. 首次进系统后的一站式设置

- 完成下方 [§5 刷机后系统修复](#5-刷机后系统修复)（`SecureToken` 修复 + `uke-sep-tool` + `com.uke.sep-sync.plist`）与 [§6 核心用户态守护进程与工具](#6-核心用户态守护进程与工具)（`uke-rotationsync` + `/Applications/UniXNU Updater.app`）。
- 运行 `sudo python3 scripts/install-userland-components.py --apply` 然后 `python3 scripts/check-userland-components.py --strict`，安装所有 MISSING 的 `required`/`recommended` 组件（灵动岛、NPU/ANE、AppleAuthStore 等 —— 见 [`docs/build/USERLAND-COMPONENTS.md`](USERLAND-COMPONENTS.md)）。
- 安装 **`UniXNU Updater.app`**（`https://github.com/TongHuaQWQ/UniXNU-Updater/releases`）与 **`UniXNU Doctor.app`**（`https://github.com/TongHuaQWQ/UniXNU-Doctor/releases`）到 `/Applications/`，用 Updater 安装 **Apple ID / App Store / iCloud 套件**（`AppleAuthStore` 四件套 + 自动获取 FairPlay 引擎 + `auth_native_mode.txt=fast` + `cdpd_guard.txt=0` + 可写 `/System/Volumes/Data/Library/Apple` 修复），再用 Doctor 的 `--cli` 跑完 20 项全栈自检（含 Safari / `AppCryptex` 挂载于 `/System/Volumes/Preboot/Cryptexes/App`）。
- 此后，**所有未来的内核、UEFI、GPU 与用户态更新都通过 `UniXNU Updater.app` 在平板端无线完成**，带 A/B 槽保护（不需要 PC / fastboot）。

## 5. 刷机后系统修复

1. **修复 macOS 改密码（`passwd` / 系统设置报 `AKS Code: e00002c7`）**：
   ```sh
   sudo dscl . -append /Users/unixnu AuthenticationAuthority ";DisabledTags;SecureToken"
   ```
2. **安装 `MinimalAppleACM` + `MinimalAppleSEP` 密码同步守护进程（`acm=3 sep=3` 时必需）**：
   - 没有 `uke-sep-tool` + `com.uke.sep-sync.plist`，`MinimalAppleSEP` 会 fail closed，GUI 管理员密码提示会拒绝密码。
   ```sh
   clang -O2 -Wall -Wextra -Ipackage/minimal-applesep \
     -framework IOKit -framework CoreFoundation \
     tools/sep/uke_sep_tool.c -o /usr/local/bin/uke-sep-tool
   sudo codesign -s - -f --pagesize 16384 /usr/local/bin/uke-sep-tool
   sudo install -m 644 -o root -g wheel tools/sep/com.uke.sep-sync.plist /Library/LaunchDaemons/com.uke.sep-sync.plist
   sudo launchctl bootout system/com.uke.sep-sync 2>/dev/null || true
   sudo launchctl bootstrap system /Library/LaunchDaemons/com.uke.sep-sync.plist
   sudo /usr/local/bin/uke-sep-tool status
   ```

## 6. 核心用户态守护进程与工具

1. **四向触控旋转同步（`uke-rotationsync`）**：
   ```sh
   clang -O2 -fobjc-arc -framework Foundation -framework IOKit -framework CoreGraphics \
     tools/rotationsync/uke-rotationsync.m -o /usr/local/bin/uke-rotationsync
   sudo codesign -s - -f --pagesize 16384 /usr/local/bin/uke-rotationsync
   # 若存在 tools/rotationsync/com.uke.rotationsync.plist，安装并 bootstrap 到 /Library/LaunchDaemons/
   ```
   （或直接 `sudo bash tools/rotationsync/install.sh`。）
2. **Gunyah EL2 4K ARM64 Linux 运行器（`uke-vmm`）**：
   - 必须针对 16 KiB 的 `UKE_GUNYAH_DEFAULT_SHM_SIZE`（`package/UkeGunyahAbi.h`）编译。
   ```sh
   clang -O2 -Wall -Wextra -pthread -framework IOKit -framework CoreFoundation \
     -Ipackage tools/gunyah/uke-vmm.c -o /usr/local/bin/uke-vmm
   sudo codesign -s - -f --pagesize 16384 /usr/local/bin/uke-vmm
   /usr/local/bin/uke-vmm info && /usr/local/bin/uke-vmm selftest
   ```
3. **平板端 OTA 更新器（`TongHuaQWQ/UniXNU-Updater`）**：
   - 从 `TongHuaQWQ/UniXNU-Updater` releases 安装 `/Applications/UniXNU Updater.app`。
   - 支持 Linux/macOS 双引擎 CI dispatch、原地更新 `vendor_boot` 内核与 `NativeAdrenoMetalV2`，并通过 `/Library/Application Support/UniXNUUpdater/trust-registry.json` 持久跟踪 CDHash（避免内核更新后丢失 GPU 或 auth 的 CDHash）。
4. **灵动岛（`uke-island-setup` + `uke-bind-mount`）**：
   - 按需启用 26C5035r 灵动岛（原地 patch 已安装的 `MenuBarAgent.app` 副本，不分发 Apple 二进制）。源码/plist：`tools/dynamic-island/`；完整命令：`docs/build/USERLAND-COMPONENTS.md` §灵动岛。
   - 需要内核 bindfs 支持（已在 `patches/xnu/series` 中）以及精确的 26C5035r `MenuBarAgent`（15,876,048 B）。用 `touch /private/var/db/uke-dynamic-island-disabled` 关闭。
   - **TrustCache**：`uke-bind-mount` 带 `com.apple.private.bindfs-allow`；未注册进内核 trustcache 的新编译二进制会被 AMFI 杀掉（`Killed: 9`，真机验证）。复用已受 trustcache 认可的二进制，或先把它的 CDHash 注册进 trustcache。`uke-island-setup` 没有私有 entitlement，可自行编译运行。已知 r24 trustcache CDHash：`181683a7fbc26a77e24c1034a867243a8915e032`。
5. **Hexagon NPU / ANE（`x1e-aned`、`x1e-npud` 等）**：
   - 用户态源码锁定在 `sqlsec/Snapdragon-Hackintosh` @ `c0d3d98`（`tools/npu/fetch-x1e-sources.sh` + `tools/npu/README.md`）。
   - **内核 `X1ECdsp` / `ANEDriver` / `H11ANEIn` 支持尚未进入本公共仓库。** 体检脚本在公共构建上会把用户态路径报为 MISSING；在内核驱动上游之前，不要声称 NPU/ANE 可用。
