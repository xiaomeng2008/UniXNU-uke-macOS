# UniXNU OTA 维护、组件版本台账与内核大更新联动手册

> **新开 AI 会话 / 维护者必读**：本文档定义 `UniXNU-uke-macOS`（设备仓）与 `UniXNU-Updater`（更新器）之间完整的版本管理、签名发布、开发者本地台账以及**内核大更新强制联动用户态更新**的维护规范。

---

## 1. 核心架构与文件分工

| 文件 / 路径 | 所在位置 | 职责 |
|---|---|---|
| `ota-catalog.json` + `.sig` | `UniXNU-uke-macOS` 根目录 | 稳定版/快更版通道元数据、CI 独立组件目录（含组件小版本号 `0.0.1` 起步）、`channels.stable.required_userland` 内核强制联动清单 |
| `ota-changelog.json` + `.sig` | `UniXNU-uke-macOS` 根目录 | 稳定版更新日志、`latest.required_userland` 内核强制联动清单、以及 `userland_updates`（9+ 项 Ed25519 签名的热更新用户态组件） |
| `scripts/publish-userland-ota.py` | `UniXNU-uke-macOS/scripts/` | 维护每个热更组件的独立 SemVer 小版本号，计算 SHA-256 与 Ed25519 签名并自动重签 `ota-changelog.json.sig` |
| `userland-components.json` | `UniXNU-uke-macOS` 根目录 | 面向 AI Agent 与 `scripts/check-userland-components.py` 的用户态健康检查注册表 |
| `/Library/Application Support/UniXNUUpdater/component-versions.json` | **平板本机**（`0644 root:wheel`） | 本地组件版本台账。Updater 每次安装完组件自动写入版本号；开发者本地修补/自编组件时将版本写高于云端，即可彻底屏蔽旧版覆盖提醒 |
| `/Library/Application Support/UniXNUUpdater/trust-registry.json` | **平板本机**（`0644 root:wheel`） | 持久化 16K AMFI CDHash 注册表（`apple-auth-store` 四件套、`nativemetal-v2` 等），确保单更内核/GPU/AuthStore 互不掉签 |
| `work/keys/ota-ed25519.priv` | **维护者离线本机**（严禁提交 Git） | 官方 Ed25519 签名私钥（对应 GitHub Secret `OTA_SIGNING_KEY` 与公钥 `uxed1:OFOJ+ojENDiloQq3O85USdsTTs6trosqfiEyZw2JllE=`） |

---

## 2. 规则红线（严禁违反）

1. **禁止在 Updater UI 中添加「忽略当前版本」按钮**：普通用户不得跳过或忽略已发布的用户态/驱动更新，以免缺失配套驱动导致系统异常。开发者屏蔽本地已修补组件一律通过 `component-versions.json` 写高版本号实现。
2. **禁止推送依赖私有内核驱动或未入 TrustCache 的实验组件**：如 Hexagon NPU/ANE（`x1e-aned` 等）内核驱动尚未进入公共设备仓，严禁加入公共 `ota-changelog.json`。
3. **`uke-bind-mount` 不要随意重编**：它携带 `com.apple.private.bindfs-allow`，强依赖已有 TrustCache 中的 CDHash（`181683a7fbc26a77e24c1034a867243a8915e032`）。除非同步更新内核默认 TrustCache 或改走 `trust-registry.json` 重封，否则保持原预编译二进制不动。
4. **任何修改 `ota-catalog.json` 或 `ota-changelog.json` 后必须立刻重签 `.sig`**，否则 Updater 的 Ed25519 强校验会拒收。

---

## 3. 场景一：单独更新某一个热更用户态组件（`0.0.1` → `0.0.2`）

适用于 `uke-rotationsync`、`uke-sep-tool`、`uke-vmm`、`uke-linux`、`uke-island-setup` 及各 LaunchDaemon plist：

1. **更新二进制或配置文件**：
   - 二进制替换到 `prebuilt/userland/<name>`（确保 `arm64` Mach-O + `codesign --force --sign - --pagesize 16384`）；
   - plist / 脚本修改 `tools/...`。
2. **单独递增该组件的小版本号**：
   - 编辑 `scripts/publish-userland-ota.py` 中的 `PACKAGES` 列表，**只把改动项的版本号从 `"0.0.1"` 升到 `"0.0.2"`**（未改动项保持原版本号，不会惊动已安装用户）。
3. **生成清单并 Ed25519 签名**：
   ```sh
   cd /home/tonghua/Code/mcOS/work/push/macOS-ForUke
   python3 scripts/publish-userland-ota.py --key /home/tonghua/Code/mcOS/work/keys/ota-ed25519.priv
   ```
4. **本地校验并推送**：
   ```sh
   python3 -c "import json, pathlib; json.loads(pathlib.Path('ota-changelog.json').read_text()); print('OK')"
   git add prebuilt/userland/ tools/ scripts/publish-userland-ota.py ota-changelog.json ota-changelog.json.sig
   git commit -m "chore(ota): bump <component-id> to 0.0.2"
   git push mine HEAD:refs/heads/main
   ```

---

## 4. 场景二：发布「内核大更新」并强制联动更新配套用户态

当新内核修改了内核/用户态 ABI、新增了注入白名单或修复了需要配套用户态才能生效的功能时，**必须启用 `required_userland` 强制联动**，防止用户只刷了新内核却留着旧用户态：

1. **先按场景一更新配套用户态组件并升小版本号**（例如将 `sep-sync-bin` 升至 `0.0.2`，或将 `ota-catalog.json` 中 `apple-auth-store` 升至 `0.0.2`）。
2. **在 `ota-changelog.json` 的 `latest.required_userland` 与 `ota-catalog.json` 的 `channels.stable.required_userland` 中登记强制依赖**：
   ```json
   "required_userland": [
     {
       "id": "sep-sync-bin",
       "min_version": "0.0.2",
       "reason": "v1.2.0 内核升级了 MinimalAppleSEP ABI，需同步更新 uke-sep-tool"
     },
     {
       "id": "apple-auth-store",
       "min_version": "0.0.2",
       "reason": "v1.2.0 内核新增 9 个注入守护进程，需同步更新 PR #12 四件套"
     }
   ]
   ```
3. **重签两个清单文件**：
   ```sh
   cd /home/tonghua/Code/mcOS/work/push/macOS-ForUke
   python3 scripts/publish-userland-ota.py --key /home/tonghua/Code/mcOS/work/keys/ota-ed25519.priv
   python3 scripts/sign-ota.py sign-manifest \
     --key /home/tonghua/Code/mcOS/work/keys/ota-ed25519.priv \
     --in ota-catalog.json --out ota-catalog.json.sig
   ```
4. **Updater 端强制联动行为（`>= v0.4.9`）**：
   - 在「可用更新」弹窗中，所有命中 `required_userland` 且本地版本 `< min_version`（或文件缺失）的组件会**默认勾选并锁定禁用取消勾选**，标注红色 **`随内核强制更新`** 及原因；
   - 当用户点击主卡片 **「立即更新」** 刷写内核时：
     - 若存在尚未在个人 Fork 编译产出的必装 CI 组件（如 `apple-auth-store`），Updater 会**拦截内核刷写**并提示先触发云端构建；
     - 若必装配套组件均已就绪，Updater 会弹窗告知并**自动先安装全部必装用户态组件**，全部成功后再自动继续执行内核刷写，保证内核与用户态严丝合缝。
5. **推送主线并同步稳定版 Tag / Release**：
   - 更新 `ota-catalog.json` (`channels.stable.version` / `tag`) 与 `ota-changelog.json` (`latest` + `history`)，重签 `.sig`；
   - 推送 `main`、打标签 `vX.Y.Z` 并在 GitHub Releases 发布对应 Release（使稳定版与快更版保持一致）。

---

## 5. 场景三：开发者本地屏蔽已修补组件（`component-versions.json`）

作为开发者，当你通过 SSH 或本地编译在平板上装入了高于云端的测试版组件时，**不要改 Updater 代码**，直接更新平板上的本地版本台账即可：

- **台账路径**：`/Library/Application Support/UniXNUUpdater/component-versions.json`
- **判定逻辑**：
  1. 若磁盘上目标文件缺失，**永远不会隐藏**（保证缺文件必修复）；
  2. 若磁盘文件存在且 `component-versions.json` 中 `localVer >= remoteVer`（按 SemVer 比较），Updater 直接隐藏该组件，不再提示更新；
  3. 当云端未来发布更高版本（如 `0.0.2` > `0.0.1`）时，更新会自动重新出现（除非你明确写了 `99.0.0` 锁定开发版）。
- **平板快捷写入示例（SSH）**：
  ```sh
  sudo python3 - <<'PY'
  import json, pathlib
  p = pathlib.Path('/Library/Application Support/UniXNUUpdater/component-versions.json')
  p.parent.mkdir(parents=True, exist_ok=True)
  d = json.loads(p.read_text()) if p.is_file() else {'schema_version': 1, 'components': {}}
  d.setdefault('components', {}).update({
      'apple-auth-store': '0.0.2',   # 高于云端 0.0.1，屏蔽旧版提醒
      'nativemetal-v2': '99.0.0',    # 锁定本地自编 GPU 驱动
  })
  p.write_text(json.dumps(d, indent=2, sort_keys=True) + '\n')
  PY
  ```
- **如何排查**：点击 Updater 右下角 **「导出诊断…」**（`⌘D`），报告末尾会打印 `## Component Versions Ledger` 完整内容。

---

## 6. 场景四：发布新版 `UniXNU-Updater`

1. 修改 `work/push/UniXNU-Updater/src/UniXNUUpdater.m` 与 `VERSION`（如 `0.4.9`）。
2. 在平板 `192.168.1.105` 上实机编译验证（`-Wall -Wextra -Werror` + `codesign --verify --strict --deep`）。
3. 提交、推送 `main` 并打 `v0.4.9` 标签：
   ```sh
   cd /home/tonghua/Code/mcOS/work/push/UniXNU-Updater
   git push origin main
   git tag -f v0.4.9 HEAD
   git push origin refs/tags/v0.4.9 --force
   ```
4. `.github/workflows/build.yml` 会自动在 `macos-26` 上编译、签名并在 Release `body` 内联 `<!-- unixnu-ota-verify sha256 / ed25519_sig -->` 块（让旧版 `>= v0.4.7` 仅凭 `api.github.com` 即可秒检自更新，不依赖 `objects.githubusercontent.com`）。

---

## 7. 默认 CI 工作流、双发布通道与 Ed25519 签名

- **默认内核工作流**：`.github/workflows/build-kernel-linux.yml`（纯 Ubuntu Linux 交叉构建，约 8 分钟，零 macOS runner 排队）。
- **双通道**（在 `ota-catalog.json` 与 `ota-changelog.json` 中声明）：
  - **Stable（`稳定版`，`UniXNU Updater.app` 默认）**：读取经过 Ed25519 验证的 `ota-catalog.json`（`channels.stable`）+ `ota-changelog.json` + GitHub Releases（`releases/latest`）。只有真机验证后才提升 `channels.stable.version` 并打 `vX.Y.Z` 标签。
  - **Fast（`快更版`）**：跟踪最新 GitHub tag（`/tags?per_page=1`）与 `main` HEAD 的绿色 Linux CI 构建。
- **Ed25519 产物与清单签名**：
  - 签名工具：`scripts/sign-ota.py`（RFC 8032 Ed25519，域分离前缀 `UX-ED25519-FILE-v1` 与 `UX-ED25519-MANIFEST-v1`）。
  - 只要设置了仓库 secret `OTA_SIGNING_KEY`（`uxedpriv1:...`），CI 工作流（`build-kernel-linux.yml`、`build-uefi.yml`、`build-apple-auth-store.yml`、`build-nativemetal-v2.yml`）就会自动生成 `.sig` 文件。
  - **绝不提交私钥**（`uxedpriv1:...`）。只提交公开的 `.sig` 文件以及 `ota-catalog.json` 中的 `uxed1:...` 公钥。
  - 每次编辑 `ota-catalog.json` 或 `ota-changelog.json` 后，推送前重新签名：
    ```sh
    python3 scripts/sign-ota.py sign-manifest --key /path/to/ota-ed25519.priv --in ota-catalog.json --out ota-catalog.json.sig
    python3 scripts/sign-ota.py sign-manifest --key /path/to/ota-ed25519.priv --in ota-changelog.json --out ota-changelog.json.sig
    ```

## 8. 新增配套 App 或用户态组件

- 在 `ota-catalog.json` 的 `components` 下注册新的配套 app（`kind: "app_zip"`，安装到 `/Applications/<Name>.app`）或用户态组件，并重签 `ota-catalog.json.sig`。`UniXNU Updater.app` 会动态校验并安装 `app_zip` 包（SHA-256 + Ed25519 + `codesign`），无需发布新的 Updater 版本。
- 为本地检测/修复（刷机不会安装用户态），把组件加入 `userland-components.json`（files、launchd labels、tier、source、repair、verify），让 `python3 scripts/check-userland-components.py` 能报告它。见 `userland-components.json` 规则与 [`docs/build/USERLAND-COMPONENTS.md`](USERLAND-COMPONENTS.md)。
- 通过 OTA 发布仓库内的用户态组件（无需 GitHub Release、无需重启）：把已签名的 arm64 二进制放入 `prebuilt/userland/`（或复用 `tools/...` 下的 plist/脚本），只在 `scripts/publish-userland-ota.py` 的 `PACKAGES` 中提升**改动组件自己的 SemVer**（`0.0.1` → `0.0.2`），然后运行 `python3 scripts/publish-userland-ota.py --key <ota-ed25519.priv>` 刷新 `ota-changelog.json` 中已签名的 `userland_updates`（并重签 `.sig`）再提交。若内核大更新需要强制联动用户态更新，把它们列入 `latest.required_userland`（`ota-changelog.json`）与 `channels.stable.required_userland`（`ota-catalog.json`）—— 见本文档第 4 节。保留已通过 trustcache 的预编译 `uke-bind-mount`（CDHash 181683a7...）—— 未同步更新 trustcache 前不要用新编译的替换它。
- 所有需要 AMFI TrustCache 白名单的用户态二进制，都必须把其 16K CDHash 登记到 `/Library/Application Support/UniXNUUpdater/trust-registry.json`（按组件名索引），确保内核、GPU 与 `AppleAuthStore` 更新重包 `vendor_boot` 时互不掉签。已安装组件版本记录在 `/Library/Application Support/UniXNUUpdater/component-versions.json`（绝不给终端用户添加「忽略版本」UI 按钮）。
