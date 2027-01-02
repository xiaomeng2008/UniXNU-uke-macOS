# 存储架构：256 GB UFS 4.0 主力、8+128 GB UFS 3.1 自动兼容

本仓库以 **8+256 GB（UFS 4.0）** 为主力真机验证 SKU，同时在**同一份通用 16K 内核与 UEFI** 中兼容 **8+128 GB（UFS 3.1）** —— **不要**全局禁用 MCQ，也不要为 128 GB 单独 fork 内核。

## 8+128 GB 机型的硬件差异（已对照原厂出厂镜像与 `uke-linux#20` 验证）

- **相同部分**：SoC（SM7675）、8 GB DRAM 布局、原厂 DTBO（单板条目 `0x08 0x00`）、UEFI（`boot.img`）、GPT LUN 0–5 布局（`boot_a`/`vendor_boot_a` = 96 MiB，`super` ≈ 11 GiB），以及 32 MiB 的 `userdata` 尾部日志（由 GPT `last_lba` 动态计算）。
- **不同部分**：
  1. **UFS 3.1 闪存**（例如 SK hynix `HN8T05DEHKX073`，`bSpecVersion = 0x0310`）替代 UFS 4.0（`0x0400`）。虽然 SM7675 主机控制器报告 UFSHCI `ver=0x400` 且 `CAP.MCQS=1`，但在 UFS 3.1 上启用 MCQ 会在重负载写入时触发 `OCS error = 4` 复位风暴。
  2. **更小的 `userdata` 分区**（可用约 104–106 GiB，而 256 GB 机型约 225 GiB）。默认 `192 GiB` 的 APFS Data seed 会被 `native_ufs_store_open()` 拒绝（`reason = "size"`）。

## 通用内核如何自动适配两者

- `drivers/ShengUfs/NativeUfs.cpp`（`enableUfsMcq()`）：在启用 8 队列 MCQ 之前，驱动会在 bring-up slot 0 上查询 UFS Device Descriptor 的 `bSpecVersion`（偏移 `0x10..0x11`）：
  - **256 GB / 512 GB UFS 4.0（`devSpec >= 0x0400`）**：保持不变，进入全速 8 队列 UFSHCI 4.0 MCQ（`gMcqStatus = 1`，`3.22 GB/s`）。
  - **8+128 GB UFS 3.1（`0 < devSpec < 0x0400`）**：自动停留在 **Legacy 单 doorbell 模式**（`gMcqStatus = -7`），无需自定义 `boot-args` 即可避开 `OCS error = 4`。
  - **覆盖参数**：`native-ufs-mcq=0` 可在任意设备上强制 Legacy 模式；`native-ufs-mcq=2` 可在 UFS 3.1 上强制启用 MCQ（仅测试用）。

## 8+128 GB 用户 / Agent 操作步骤

1. **内核与 UEFI**：使用**完全相同**的通用 16K `boot.img` 与 `vendor_boot.img`（`build-kernel-linux.yml` / `build-kernel-min.yml`，`ram_sku=auto`）。**不要**修改 `board.toml`，也不要全局禁用 MCQ。
2. **构建 80 GiB APFS Data Seed（必需 —— 不要用 192 GiB seed）**：
   - **通过 GitHub Actions**（`build-data-seed.yml`，`ubuntu-latest` 纯 Linux 构建，无需 macOS runner）：dispatch 时填 `data_gib=80`（`80 + ~16.4 root + 1 log reserve ≈ 97.4 GiB < 104 GiB`），并保持 `volume_uuid=BB2462E2-040E-4F82-9C69-CACB7A872551`。
   - **或在 macOS 本地（可选 —— 只需 Data Seed 时优先用上面的 Actions，无需 Mac）**：
     ```sh
     sudo python3 scripts/make-macos-data-seed.py "$OS_IMAGE" build/macos-data-seed/data.dbr \
       --gib 80 \
       --volume-uuid BB2462E2-040E-4F82-9C69-CACB7A872551
     ```
   - 首次初始化：带 `data-reset=1` 启动一次，让 80 GiB 的 `SHNGDATA` 存储写到 `userdata` 末尾，之后移除 `data-reset=1`。
3. **显示 / 触控面板批次检查（与存储容量无关）**：
   - 原厂 `uke` 有两种 `o82` 面板（CSOT `42 02 0b` 与 Tianma `36 02 0a`）。默认构建内嵌 `novatek_nt36532_o82_fw_csot.bin`；如果天马屏机型触控无响应，换用 `novatek_nt36532_o82_fw_tm.bin`（已列在 `proprietary-files.txt`）。
4. **8+128 GB 真机验证与诊断**：
   - 自动回退为编译/逻辑验证，等待 8+128 GB 社区真机报告。收集：
     ```sh
     ioreg -rn NativeUfsBlock | grep UkeUfsDiag
     # 8+128 GB UFS 3.1 预期：spec=0x0310 ... mcq=-7
     # 256/512 GB UFS 4.0 预期：spec=0x0400 ... mcq=1
     ```
