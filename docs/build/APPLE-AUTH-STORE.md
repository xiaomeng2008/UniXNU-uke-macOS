# UniXNU/AppleAuthStore 与 macOS 27.3 用户态配置（真机验证）

## 安装（推荐一键）

- **推荐：通过 `UniXNU Updater.app`**：
  - 在个人 Fork 上 dispatch `build-apple-auth-store.yml`（`platform=macos`、`pagesize=16384`）（或使用已签名的 release catalog），然后打开 **`UniXNU Updater.app`** → **「其他可用更新」** → 安装 **Apple ID / App Store / iCloud 套件**。
  - Updater 会自动安装**四件套**（`libunixnu_apple_auth_store.dylib`、`unixnu-anisetted` `:6969`、`unixnu-sapd` `:8099`、`unixnu-nacd` 零 VM APNs/NAC），把官方 FairPlay 引擎（`libCoreFP.so`、`libstoreapi.so`）下载到 `/private/var/db/unixnu-auth/fp-engines/`，补齐 `auth_native_mode.txt=fast` 与 `cdpd_guard.txt=0`（若不存在），把只读的 `/System/Volumes/Data/Library/Apple` 符号链接转换为真实可写目录（修复 Xcode / Apple `.pkg` 的 `system_installd` `Code=100`），把全部 16K CDHash 登记到 `/Library/Application Support/UniXNUUpdater/trust-registry.json`，并原地重包 `vendor_boot`。

- **手动注意事项**：
  - 内核注入补丁（`apple-auth-store-inject.patch` + `csops-entitlements-teamid.patch`）已包含在 `patches/xnu/series` 中，仅当 `/Library/Application Support/UniXNU/AppleAuthStore/libunixnu_apple_auth_store.dylib` 存在时才自动激活。
  - 安装 `AppleAuthStore` 之前，移除任何遗留的 `libuke_appleid.dylib` 或 `redwood_anisetted`（`com.uke.anisetted`）（互斥）。

## 三件套/四件套路径与守护进程

- **四件套 `AppleAuthStore` 栈**（由 `build-apple-auth-store.yml` 构建）：
  - `/Library/Application Support/UniXNU/AppleAuthStore/libunixnu_apple_auth_store.dylib`（包含 macOS 进程别名 + `+[AMSDevice deviceGUID]` 按设备 `en0` MAC 回退）
  - `/usr/local/bin/unixnu-anisetted`（`127.0.0.1:6969`，LaunchDaemon `org.unixnu.anisetted`）—— 首次运行时在 `/private/var/db/unixnu-auth/adi/state.json` 生成每机唯一 ID（绝不硬编码设备 ID）
  - `/usr/local/bin/unixnu-sapd`（`127.0.0.1:8099`，LaunchDaemon `org.unixnu.sapd`）+ FairPlay 引擎（`libCoreFP.so`、`libstoreapi.so`）位于 `/private/var/db/unixnu-auth/fp-engines/`
  - `/usr/local/bin/unixnu-nacd`（LaunchDaemon `org.unixnu.nacd`）—— 零 VM APNs/NAC，每机独立序列号与 ID

## `/private/var/db/unixnu-auth/` 下的运行时开关（缺失时由 `UniXNU Updater.app` 自动补齐）

- `auth_native_mode.txt` = `fast` —— App Store 原生 `/auth/v1/native/fast` 登录必需
- `cdpd_guard.txt` = `0` —— 关闭 iOS 非 SEP 的 `cdpd` 短路，让 macOS 27.3 能注册 Octagon（`otctl status` → `State: Ready`）并同步 iCloud Passwords / 钥匙串

## `system_installd` 所需可写 `/Library/Apple`

- 在 UniXNU Data 卷上，`/System/Volumes/Data/Library/Apple` 必须是**真实可写目录**（从 `/System/Library/Templates/Data/Library/Apple` 拷贝），**不能**是指回只读 rootfs 的符号链接。否则 `system_installd` 在创建 `/Library/Apple/System/Library/InstallerSandboxes` 时会报 `PKInstallErrorDomain Code=100`（阻塞 Xcode 首次启动包和 Apple `.pkg` 安装）。

## Rootfs 可用空间镜像（`patches/xnu-12377/macos-rootfs-statfs-data-space.patch`）

- 在 `vfs_getattr()` 中把 `/System/Volumes/Data` 的块计数镜像到 `/`，让 `appstoreagent`、`installer` 和 Finder 看到完整的 Data 卷容量，而不是约 2.9 GB 的封存 System Cryptex DMG（修复安装 Xcode 时的 `ASDErrorDomain Code=706`）。

## 诊断分诊

- 用户可以在 `UniXNU Updater.app` 中点击 **「导出诊断…」**（`⌘D`）导出脱敏报告，包含槽位状态、Ed25519 策略、`AppleAuthStore`/FairPlay 状态、`auth_native_mode.txt`/`cdpd_guard.txt`、`/Library/Apple` 类型、`df -h`、`otctl` 状态行、GPU bundle 哈希以及 `trust-registry.json`。
