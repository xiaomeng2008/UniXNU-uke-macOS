# 内存架构：8 GB 主力、12 GB 自动兼容（单一通用内核）

本仓库以 **8 GB 为主力真机验证 SKU**（可用内存 `7.19 GiB`），同时在**同一份内核构建**中保留完整的 **12 GB 兼容性** —— **不要**为 12 GB 单独 fork 或编译另一份内核。

## 8 GB 与 12 GB 如何自动协同

1. **板级契约（`board.toml` + `dts/uke.dts`）**：
   - 保持 `dram_base = "0x80000000"`、`dram_size = "0x80000000"`（与 `dts/uke.dts` 的 `memory@80000000` 一致）、`owned_memory_size = "0x130000000"`（安全的 4.75 GiB 回退值）、`owned_memory_excluded_ranges = 64`、`owned_memory_outside_ranges = 64`、`loader_inputs = true`。
   - 把 `dram_base`/`dram_size` 保持在低 2 GiB bank 上，使 `window-outside-memory-adoption` 在 **8 GB 与 12 GB 机型上都能**认领约 1.2 GiB 的低区 RAM。
2. **UEFI（`uefi-uke` 16K 统一构建）**：
   - 在 SEC MMU 中以 `NoHob + MEM_RES`（1 GiB L1 块，零额外页表）映射 `0xA00000000..0xB00000000`（12 GB 机型的上部 4 GiB），因此 8 GB 机型永远看不到、也不会从该区域分配。
   - 在 12 GB 机型上，`UkeBootMemoryDxe` 从实时 ABL DT 的 `/memory` 节点检测上部 bank，并通过 `gDS->AddMemorySpace(EfiGcdMemoryTypeSystemMemory, ...)` 把非保留的 2 MiB 对齐区间注册进 GCD。
3. **DarwinBoot（`window auto`）**：
   - 依据实时 UEFI 内存映射自动设定高区 DRAM 窗口：8 GB SKU 约 6 GiB（`0x880000000..0xA00000000`），12 GB SKU 约 10 GiB（`0x880000000..0xB00000000`）；64 个 excluded-range 槽位确保 `0x9FFDF0000..0xA00000000` 的 Boot Stamps / PRAM 空洞不会被并入可用内存。
4. **XNU 运行时伸缩（`max_mem`）**：
   - `patches/exp-16k/uke-enable-16k-pg.patch`：运行时设置默认 `vm_compression_limit`（`max_mem <= 8 GiB` 时为 `163840` = **2.5 GiB**；`max_mem > 8 GiB` 时为 `262144` = **4.0 GiB**；显式的 `vm_compression_limit=<pages>` 启动参数仍可覆盖）。
   - `patches/exp-16k/macos-jetsam-swap-policy.patch`：`vm.compressor.swap_high_pct` 在 `<= 8 GiB` 时为 **60%**，在 `> 8 GiB` 时为 **75%**。

## 12 GB 用户 / Agent 必守规则与说明

- **绝不**用 12 GB 固定窗口值覆盖 `board.toml`（`dram_base = "0x8C0000000"`、`dram_size = "0x240000000"`、`owned_memory_size = "0x180000000"`），也不要注入 `memory-window-high=1`（它会破坏 `devicetree.py` 的 DTS 匹配、禁用低区 outside adoption，而且 `memory-window-high=1` 没有任何代码消费者）。
- **CI `ram_sku` 输入（`auto` / `8g` / `12g`）**：三个选项构建的是**同一份通用 8G/12G 内核**，并运行内存契约检查（保留用于兼容 `UniXNU-Updater`）。
- **本地 `userdata` 镜像说明**：12 GB 机型的 `userdata` GPT `last_lba` 可能不同（例如 `0x3b147fa`，而 8 GB / 256 GB 是 `0x38417fa`）。本地运行 `unixnu userdata` 前先读取平板上 `userdata` 的 GPT 条目（仅内核的 CI 构建不受影响）。
- **验证状态与 12 GB 诊断命令**：维护者只有一台 **8 GB** 平板（`7.19 GiB` 真机验证）；12 GB 自动检测与运行时伸缩为**编译/CI 验证，等待 12 GB 社区真机反馈**。协助 12 GB 用户验证或排查内存时，收集：
  ```sh
  sysctl hw.memsize vm.pages vm.pages_excluded vm.compressor.swap_high_pct vm.compressor.pages_compressed_limit
  ioreg -p IODeviceTree -n chosen | grep -E "darwinboot-memory|dram-"
  ```
