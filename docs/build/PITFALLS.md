# 已知踩坑清单（省掉一轮 30 分钟的 CI）

1. **Apple `ld64`（macOS CI）vs `ld64.lld`（Linux 交叉构建）**：
   - Apple `ld64` 拒绝静态内核链接中未解析的 `__attribute__((weak_import))` —— 改用弱空定义（`__attribute__((weak))`）。
   - Apple `ld64` 拒绝跨 `.o` 文件重复的 tentative C/C++ 全局变量（例如 `volatile uint32_t native_adreno_diag;`）—— 其余 TU 声明为 `extern`。
2. **本地 Feed 覆盖 vs 核心子模块**：
   - `UniXNU` 核心自带的 `kits/ArmSmmu4K` / `drivers/*` 子模块较旧。任何在板级升级过的 kit/驱动（例如为 `QcomIris` 的 `ArmSmmu4KDevice` 升级的 `kits/ArmSmmu4K`，或为 WCN6750 的 `skip_rx_break` 升级的 `drivers/QcaBluetooth`）**必须**在本仓库本地跟踪，并在 `feeds.toml` 中用 `local = "..."` 声明。
3. **Mesa `meson setup` 在 macOS Python 3.15+ 上**：
   - 需要通过 Homebrew 安装 `glslang`（`glslangValidator`），并在 Python venv 中安装 `meson mako pyyaml packaging setuptools`。
4. **GitHub macOS ARM64 Runner 排队**：
   - 若任务报 `"The job was not acquired by Runner of type hosted even after multiple attempts"`，这是 GitHub 临时容量拥塞，不是代码错误 —— 重新 dispatch 工作流即可。
5. **持久化 `userdata` 尾部日志（`log=1`，最后 32 MiB）**：
   - `UkeLastLog.c` 每 2 秒把 16 KiB 的 `UKELLOG1` 记录写入 `userdata` 最后的 8192 × 4 KiB 块。
   - panic/死机后抓取：成对刷回原厂 `boot_a` + `vendor_boot_a` → `fastboot reboot recovery` → `adb shell 'size=$(blockdev --getsz /dev/block/by-name/userdata); skip=$((size/8-8192)); dd if=/dev/block/by-name/userdata bs=4096 skip=$skip count=8192 of=/tmp/ukelog.bin'` → `adb pull /tmp/ukelog.bin` → `python3 tools/decode-ukelog.py ukelog-latest.bin -o boot.log`。
   - 清零日志窗口时绝不省略 `seek=$skip`；也绝不把单独的 `libUkeUfsLog.a` 和 `ShengUfs` 一起链接。
6. **发布上游 / PR 之前**：
   - 只要更新了 `porting.toml`，就在 `UniXNU` checkout 中运行 `python3 scripts/porting-record.py check --device .`。
   - 参考文档：[UniXNU Porting](https://unixnu.com/porting/)、[Device Repositories](https://unixnu.com/porting/device-repository)、[Components](https://unixnu.com/reference/components)。
