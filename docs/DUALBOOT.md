# 双系统共存指南（Android / HyperOS + 原生 16 KiB macOS 27.3）

本指南说明如何在 **Xiaomi Pad 7 / POCO Pad X1（`uke`，SM7675）** 上实现 **Android（Slot A）与原生 16 KiB macOS 27.3（Slot B）无损双系统共存**。

> [!IMPORTANT]
> **向后兼容原则**：所有双系统能力均通过可选启动参数（`ufs-part=<name>` 与 `ota-dualboot=1`）按需启用。未传递这两个参数时，内核与脚本行为与单系统版本 **100% 一致**，不会影响现有单系统用户。

---

## 1. 架构原理与分区隔离

高通 SM7675 平台原生提供 UFS LUN 4 双槽（Slot A / Slot B）与 UFS LUN 0 主数据盘（`/dev/block/sda`，4 KiB 逻辑扇区）：

| 组件 / 槽位 | Slot A（系统一：Android / HyperOS） | Slot B（系统二：UniXNU macOS 27.3） |
| --- | --- | --- |
| **引导镜像（LUN 4）** | `boot_a` + `vendor_boot_a`（保持原厂/Root 不动） | `boot_b`（`uefi-uke` 16K）+ `vendor_boot_b`（UniXNU payload） |
| **根与数据分区（LUN 0）** | `userdata`（Android `/data`，绝不触碰） | 独立 GPT 分区（推荐命名为 `macos`，如 `sda33` / `sda35`） |
| **内核启动参数** | 原厂 Android 参数 | 在 `vendor_boot_b` 中追加 `ufs-part=macos ota-dualboot=1` |

### 为什么必须加这两个启动参数？

1. **`ufs-part=<name>`（默认 `userdata`）**：
   - `ShengUfs`（`drivers/ShengUfs/RootLayout.h`、`NativeUfs.cpp`）默认在 LUN 0 GPT 查找 `userdata`，并将 `SHNGROOT`（只读 OS/SystemOS + `.vroot` 哈希表）、`SHNGDATA`（APFS Data 卷）与 `UkeLastLog`（末尾 32 MiB 持久日志 + 256 MiB 导出区）全部放在该分区内。
   - 传入 `ufs-part=macos` 后，上述三块区域**全部自动隔离在 `macos` 分区内**，对 Android `userdata` 零读写。
   - **Fail-Closed 安全边界**：若显式传入了非法分区名（空串、超长或含非法字符），驱动会直接报错拒绝挂载，绝不静默回退到 `userdata`。
2. **`ota-dualboot=1`（默认 `0`）**：
   - 单系统模式下，`kern.unixnu_ota_flash` 会把新内核刷入非活动槽位。但在双系统模式下，macOS（Slot B）的非活动槽位正是 Android（Slot A）。
   - 开启 `ota-dualboot=1` 后，内核在 `kern.unixnu_ota_slots` 中标记 `dualboot=1`，并在 `kern.unixnu_ota_flash` 写入前直接返回 `EROFS`（状态 `dualboot_peer_protected`），防止无线更新器误覆写 Android 的 `boot_a`/`vendor_boot_a`。
   - 同时保留 `kern.unixnu_ota_slot_ctrl=switch_slot`，用于从 macOS 一键安全切回 Android。

---

## 2. 二分区容量规划（以 256 GB 机型为例）

目标分区必须同时容纳：

$$\text{目标分区容量} \ge \text{SHNGROOT}(\approx 17\text{ GiB}) + \text{Data 卷}(\text{data\_gib}) + \text{log-reserve}(1\text{ GiB}) + \text{安全余量}(\ge 1\text{ GiB})$$

| 规划场景 | 二分区 `macos` 建议大小 | `build-data-seed.yml` `data_gib` | 适用说明 |
| --- | --- | --- | --- |
| **256 GB 均衡双系统（推荐）** | **100 ~ 115 GiB** | **`80`** | 留给 Android `userdata` 约 110 ~ 125 GiB；macOS Data 卷 80 GiB，与 8+128 GB 方案完全复用 |
| **256 GB 轻量 macOS** | **64 ~ 80 GiB** | **`40` ~ `56`** | 仅保留少量应用与开发工具，最大程度保留 Android 空间 |
| **512 GB 双系统** | **220+ GiB** | **`192`** | 可直接使用默认 192 GiB Data Seed |

> [!WARNING]
> **切勿在 < 212 GiB 的二分区上使用默认的 `data_gib=192`！** 否则 `native_ufs_store_open()` 会以 `reason="size"` 拒绝挂载 Data 卷。100 ~ 115 GiB 二分区请务必使用 **`data_gib=80`**（保持 `volume_uuid=BB2462E2-040E-4F82-9C69-CACB7A872551`）。

---

## 3. 准备与刷入步骤（不动 Slot A 与 Android `userdata`）

### 步骤 1：强制备份与 B 槽状态确认
1. 在 TWRP / Root 环境下备份：
   - LUN 0 主/备 GPT（`sda` 前 24 KiB 与末尾 20 KiB）；
   - 原厂 `boot_a.img`、`vendor_boot_a.img`、`boot_b.img`、`vendor_boot_b.img`、`vbmeta_b.img`。
2. 确认 Slot B 的底层固件（`abl_b`、`tz_b`、`hyp_b`、`dtbo_b`、`modem_b`、`dsp_b` 等）与当前正常运行的 Slot A 处于同版本；若此前未关闭 B 槽 AVB 校验，需准备关闭校验的 `vbmeta_b`：
   ```sh
   fastboot --disable-verity --disable-verification flash vbmeta_b stock_vbmeta_b.img
   ```

### 步骤 2：规划 LUN 0 独立分区 `macos`
- **场景 A（已有二分区，如原 WOA `win` 分区）**：无需重分 `userdata`（Android 数据零清空），在 TWRP 下用 `sgdisk` 将原 `win` 分区重命名为 `macos`（例如分区号 35）：
  ```sh
  sgdisk --change-name=35:macos /dev/block/sda
  ```
  *(也可不改名直接复用原分区名，将启动参数改为 `ufs-part=win`)*。
- **场景 B（全新双系统）**：在 TWRP 下先备份 Android `/data`，缩小 `userdata` 后在末尾新建名为 `macos` 的 GPT 分区（建议 >= 100 GiB，4 KiB 对齐），再恢复 Android 数据。

### 步骤 3：构建双系统所需的 4 个刷写产物
1. **16K UEFI (`boot-uke-unified.img`)**：运行 GitHub Actions `build-uefi.yml`（8G/12G 通用）。
2. **16K 内核 (`kernel.macho`)**：运行包含本双系统补丁的 `build-kernel-linux.yml`（`defconfig=uke-macos_defconfig`，`ram_sku=auto`，~8 分钟）。
3. **80 GiB Data Seed (`data.dbr`)**：运行 `build-data-seed.yml`（设置 `data_gib=80`）。
4. **目标分区根镜像 (`macos-root.img`)**：
   ```sh
   # 先在平板/TWRP 获取目标分区精确字节数：
   # adb shell su -c "blockdev --getsize64 /dev/block/by-name/macos"
   python3 scripts/build-userdata-root-image.py \
     --partition macos \
     --partition-bytes <TARGET_BYTES> \
     --output build/userdata-root/macos-root.img
   ```
5. **打包 `vendor_boot_b.img`**：按常规流程打包 payload 时，在启动参数中追加：
   ```text
   ufs-part=macos ota-dualboot=1
   ```
   > 首次初始化 `SHNGDATA` 时临时附加一次 `data-reset=1`，进入系统后移除 `data-reset=1` 以便持久化保存数据。
   > 注意 `DarwinBoot` 命令行总长上限为 **1000 字节**；追加 `ufs-part=macos ota-dualboot=1` 共占 30 字节，可通过 `payload.py` 自动校验长度。

### 步骤 4：刷入 Slot B 与二分区（全程不触碰 Slot A）

> [!CAUTION]
> **刷写 `boot_b` 请务必使用 `fastboot flash boot_b`**（切勿用 `dd` 仅覆盖前 2.5 MiB）。若此前 `boot_b` 存在带 96 MiB 末尾 `AVBf` Footer 的原厂内核或 WOA `Mu-uke-avb.img`，局部 `dd` 会残留旧 `AVBf` 指针，导致 ABL 验签报错并把 Slot B 标为 `slot-unbootable:b: yes` 自动回退回 Slot A。

```sh
# 1. 成对刷入 Slot B 引导与内核 payload（绝不刷 boot_a / vendor_boot_a）
fastboot flash boot_b        boot-uke-unified.img
fastboot flash vendor_boot_b vendor_boot_b_dualboot.img

# 2. 将 SHNGROOT 根镜像刷入独立二分区（绝不刷 userdata）
fastboot flash macos         macos-root.img

# 3. 切到 Slot B 启动 macOS（首次启动）
fastboot set_active b
fastboot reboot
```

进入 macOS 桌面后，可验证双系统隔离与槽位保护已生效：
```sh
ioreg -rn NativeUfsBlock | grep UkeUfsDiag   # 确认包含 part=macos
sysctl kern.unixnu_ota_slots                 # 确认包含 active=b target=a ... dualboot=1
```

---

## 4. 双系统一键互切

### macOS（Slot B）→ Android（Slot A）
- **命令行方式**：将仓库中的 `tools/dualboot/uke-switch-slot.sh` 复制到 `/usr/local/bin/uke-switch-slot` 并赋权：
  ```sh
  sudo install -m 755 tools/dualboot/uke-switch-slot.sh /usr/local/bin/uke-switch-slot
  # 仅查看槽位状态（不重启）
  sudo uke-switch-slot --dry-run
  # 切回 Android 并重启
  sudo uke-switch-slot
  ```
- **桌面一键图标方式（免终端 / 免实体键盘）**：运行 `tools/dualboot/uke-install-switch-app.sh`（或随 `gpuaddon` `LaunchDaemon` 启动，脚本仅在 `ota-dualboot=1` 时生效），会在 `/Applications` 与当前用户桌面生成 **`SwitchToAndroid.app`**，双击确认即可无密码调用 `uke-switch-slot --yes` 切回 Slot A 并重启：
  ```sh
  sudo sh tools/dualboot/uke-install-switch-app.sh
  ```

### Android（Slot A，需 Root / KernelSU）→ macOS（Slot B）
将 `tools/dualboot/android-boot-macos.sh` 推送至平板并执行（脚本会先核验 `boot_b`、`vendor_boot_b` 和 `macos` 分区魔数，全部合法才切槽）：
```sh
adb shell "su -c 'sh /data/local/tmp/android-boot-macos.sh --part=macos --dry-run'"
adb shell "su -c 'sh /data/local/tmp/android-boot-macos.sh --part=macos'"
```
*(若设备安装了支持 A/B 槽位切换的第三方 Recovery，也可直接在 Recovery 重启菜单中切换 Slot A / Slot B。)*

### 应急 Fastboot 切回 Android（免重新刷机）
任何时候在 Fastboot 模式下只需两行命令即可无损回到 Android：
```sh
fastboot set_active a
fastboot reboot
```

---

## 5. 双系统常见体验与排障注意事项

1. **首启参数与 256 GB UFS 4.0 / Wi-Fi 要点**：
   - 参考 `docs/BRINGUP-MACOS27-UKE-20261219.md`：256 GB 机型建议保留 `gpu-metal=2 native-ufs-mcq=0 -v -uketextconsole`，并移除 `bluetooth=1`（防止内核在挂载后硬卡死）；
   - 自组装 `kernel.macho.gpuaddon` 时，若需 macOS 正常扫描/连接 Wi-Fi，需同时打包 16K 签名版 `bin/unixnu-wpa_supplicant`（并将 CDHash 写入 `kernel.macho.trustcache`）、`etc/wifi/wpa_supplicant.conf` 与 `Library/LaunchDaemons/org.unixnu.wifi.supplicant.plist`。
2. **读取二分区尾部 32 MiB 持久内核日志**：
   双系统下 `UkeLastLog` 写在目标二分区（而非 Android `userdata`）末尾 32 MiB。在 Android（Root）或 TWRP 中直接导出即可，**无需刷回原厂 boot**：
   ```sh
   adb shell 'size=$(blockdev --getsz /dev/block/by-name/macos); \
              skip=$((size/8-8192)); \
              dd if=/dev/block/by-name/macos bs=4096 skip=$skip count=8192 of=/tmp/ukelog.bin'
   adb pull /tmp/ukelog.bin ukelog-latest.bin
   python3 tools/decode-ukelog.py ukelog-latest.bin -o boot-latest.log
   ```
3. **后续更新 macOS 内核**：
   因为开启了 `ota-dualboot=1`，在 macOS 内不允许通过 `kern.unixnu_ota_flash` 写入非活动槽位（Slot A）。更新内核或 `NativeAdrenoMetalV2` 时，请切回 Android 或进入 Fastboot，将重打包好的镜像直接刷回 **`boot_b` / `vendor_boot_b`**，确保 `boot_a` / `vendor_boot_a` 永不被覆盖。
4. **系统时间（RTC）同步**：
   Android/Linux 与 macOS 均默认将硬件 RTC 按 **UTC** 解释，两者共存通常不会出现 8 小时时差；若未来与 Windows 共存，请在 Windows 中配置 `HKLM\SYSTEM\CurrentControlSet\Control\TimeZoneInformation\RealTimeIsUniversal = 1 (DWORD)`。
5. **蓝牙配对共享**：
   WCN6750 蓝牙硬件 MAC 在双系统下相同，但 Android 与 macOS 各自独立保存配对 LinkKey。同一蓝牙耳机/键鼠在另一系统重新配对后会覆盖设备端密钥；如需高频切换，建议对支持多设备记忆的蓝牙外设使用不同通道，或参考系统蓝牙 LinkKey 同步方法保持密钥一致。
6. **休眠与快速启动**：
   切换系统前请执行正常关机或重启（勿在休眠状态强行跨槽切换），避免未刷盘缓存引发文件系统不一致。
