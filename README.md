<a id="-双语--bilingual"></a>

<div align="center">

  <!-- Language Switcher -->
  <p>
    <a href="#-双语--bilingual"><picture><source media="(prefers-color-scheme: dark)" srcset="depends-data/readme/key-lang-bilingual-night.svg"><img src="depends-data/readme/key-lang-bilingual-day.svg" alt="双语 / Bilingual"></picture></a>
    <a href="docs/README_CN.md"><picture><source media="(prefers-color-scheme: dark)" srcset="depends-data/readme/key-lang-zh-night.svg"><img src="depends-data/readme/key-lang-zh-day.svg" alt="中文"></picture></a>
    <a href="docs/README_EN.md"><picture><source media="(prefers-color-scheme: dark)" srcset="depends-data/readme/key-lang-en-night.svg"><img src="depends-data/readme/key-lang-en-day.svg" alt="English"></picture></a>
  </p>

  <!-- Hero -->
  <picture><source media="(prefers-color-scheme: dark)" srcset="depends-data/readme/hero-night.svg"><img src="depends-data/readme/hero-day.svg" alt="麦麦 MaiBot：致力于了解你，用真人的方式聊天的数字生命" width="100%"></picture>

  <p><strong>Oh-My-MaiBot</strong> &middot; 基于上游 MaiBot v1.4.10 &middot; WebUI 1.10.10</p>

  <!-- Badges Row -->
  <p>
    <img src="https://img.shields.io/badge/Python-3.13-8fd6a0?style=flat-square&labelColor=5a544a&logo=python&logoColor=8fd6a0" alt="Python Version">
    <img src="https://img.shields.io/github/license/pyre-z/Oh-My-MaiBot?label=License&color=8fd6a0&style=flat-square&labelColor=5a544a&logo=gnu&logoColor=8fd6a0" alt="License">
    <img src="https://img.shields.io/badge/upstream-MaiBot%20v1.4.10-f08a5d?style=flat-square&labelColor=5a544a&logo=github&logoColor=f08a5d" alt="Upstream">
    <img src="https://img.shields.io/badge/base-GPL--3.0%20fork-ffd84a?style=flat-square&labelColor=5a544a&logo=git&logoColor=ffd84a" alt="Fork">
  </p>

  <!-- Quick links -->
  <p>
    <a href="https://github.com/Mai-with-u/MaiBot"><picture><source media="(prefers-color-scheme: dark)" srcset="depends-data/readme/key-docs-night.svg"><img src="depends-data/readme/key-docs-day.svg" alt="上游仓库"></picture></a>
    <a href="https://docs.maibot.chat"><picture><source media="(prefers-color-scheme: dark)" srcset="depends-data/readme/key-website-night.svg"><img src="depends-data/readme/key-website-day.svg" alt="上游文档"></picture></a>
    <a href="#-相比上游的改动"><picture><source media="(prefers-color-scheme: dark)" srcset="depends-data/readme/key-setup-night.svg"><img src="depends-data/readme/key-setup-day.svg" alt="改动清单"></picture></a>
  </p>
</div>

---

## 📌 这是什么

本仓库是 [Mai-with-u/MaiBot](https://github.com/Mai-with-u/MaiBot) 的**个人私有 fork**，供自建部署与本地改造使用，**不是**官方发行版。

- **上游仓库**：<https://github.com/Mai-with-u/MaiBot>
- **上游文档**：<https://docs.maibot.chat>（安装、配置、插件、使用均以上游文档为准）
- **同步基线**：MaiBot **v1.4.10** / WebUI **1.10.10**
- **本 fork 改动**：见下方[相比上游的改动](#-相比上游的改动)，完整清单以 `git log --oneline origin/main..main` 为准

> Issue 与 PR 请优先提交上游；本仓库只维护自己需要的改动。

## 🚀 部署方式

本 fork 以**源码构建镜像**方式部署，不使用上游官方镜像。

```bash
git clone https://github.com/pyre-z/Oh-My-MaiBot.git
cd Oh-My-MaiBot
docker compose build core      # 构建 oh-my-maibot:<上游版本>-fork.N
docker compose create core && docker start core
```

- 镜像标签格式 `<上游版本>-fork.N`（当前 `oh-my-maibot:1.4.10-fork.0`），避免与上游同号误判。
- WebUI 默认只绑 `127.0.0.1:18001`，对外请自行反代。
- **WebUI 前端自 1.4.10 起在镜像内构建**：上游把 Dockerfile 改成 bun 多阶段，从 `dashboard/` 源码编译后
  打包成 wheel 装进 venv，`docker compose build core` 会连带重编前端，无需单独跑 `pnpm build`。
  首次或改了 `dashboard/` 后，直接重建镜像即可：

```bash
docker compose build core
```

- 早期版本的 `docker-compose.override.yml` 会把宿主机 `dashboard/dist` 挂进容器并设
  `MAIBOT_WEBUI_USE_LOCAL_DASHBOARD=1`。**1.4.10 起该文件已停用**：它会让 WebUI 跑宿主机上的旧产物，
  绕过镜像内新构建的前端。插件自定义页的 CSP 调整已并入 `dashboard/src/lib/plugin-custom-page.ts` 源码，
  随镜像构建一并生效，不再需要 override。
- 升级后若页面弹出 **「WebUI 版本过低」**，先确认服务端给的是新版：`docker exec maim-bot-core python -c "import importlib.metadata as m; print(m.version('maibot-dashboard'))"`。
  服务端版本正确时属浏览器缓存，`Ctrl + Shift + R` 硬刷新即可——`assets/*.js` 带 `immutable`
  缓存头，旧标签页会一直跑旧 JS。

## 🔧 相比上游的改动

### 1. 本地部署适配

- `Dockerfile` 内置 `ffmpeg` / `ffprobe`，动图抽帧等能力开箱可用。
- 主程序依赖补 `psycopg[binary]`（自 1.4.9-fork.2 起）：插件要直连 PostgreSQL 时用它读库，
  `[binary]` 自带 libpq，不依赖镜像里的系统库，也不用在部署后再手动往容器 venv 补装。
  ⚠️ 宿主自带的「插件依赖自动安装」在本机不可用（停机一步会 `Bot 进程组强制回收超时`，
  依赖没装还把 Bot 卡在停机态），所以这类基础包一律预装进镜像。
- `docker-compose.yml` 改为本地 `build` 镜像、端口只绑 `127.0.0.1`、默认不启动内置 NapCat（由外部 QQ 适配器接入）；
  按 1.4.2 起的入口校验补齐 `data/MaiMBot-host:/MaiMBot/host`、`data/MaiMBot-bots:/MaiMBot/bots` 两个持久化挂载。
- `docker-compose.override.yml` 用宿主机构建出的 `dashboard/dist` 覆盖镜像内预构建产物（`MAIBOT_WEBUI_USE_LOCAL_DASHBOARD=1`），便于改前端。
- 镜像标签使用 `<上游版本>-fork.N`，例如 `oh-my-maibot:1.4.10-fork.0`。

### 2. 多模态能力进内核（不再依赖插件）

**Gemini 图片嵌入**：`GeminiClient` 补齐 `image_embedding` 协议，与文本嵌入共用同一套配置、异常与失败快照。

- 不走 google-genai SDK：2.x 的 `embed_content` 只会发 `:batchEmbedContents`，部分网关只登记了 `:embedContent`，
  因此改用 httpx 直发原生 HTTP。
- 鉴权按 `auth_type` 支持 bearer / header / query / none，未配置时回落到官方 `x-goog-api-key`。
- 不写 `request_protocol_hash`，切换后历史图片向量指纹不变，已有记忆不需要重建。

**动图理解**：`src/chat/image_system/animation.py`，GIF / WebP 抽多帧后交给视觉模型描述。

- 用「多帧图片」而不是直接送视频：视觉模型对视频通常按约 1 fps 采样，多帧图没有采样损耗，也不依赖 ffmpeg 的编码路径。
- 抽帧铺白底 PNG，避免透明区域被描述成「黑色背景」。
- 生效位置：图片描述、表情包描述与双维度标签打标、图片记忆入库（入库前转 PNG 首帧封面）。
- 1.4.9 起上游把表情识别抽成共用的 `analyze_emoji_bytes()`（注册与上传走同一条路），
  动图多帧逻辑移入该方法，因此**表情包注册与后台上传两条路径都支持动图**。
- 配置在 `visual` 节：`enable_animation_understanding`（默认 `true`）、`animation_max_frames`（默认 `6`，范围 2–16）、
  `animation_max_side`（默认 `512`，范围 128–1024）。
- 配套提示词 `prompts/{zh-CN,en-US,ja-JP}/animation_description.prompt`。

### 3. 表情包

- 上游 1.4.x 已把表情发送从 `send_emoji` 工具改成 reply 的 `attach_emoji` + embedding 双维度匹配，fork 跟随上游，
  **不再维护** `emoji.maisaka.*` 钩子与 `emoji.plugin_selector` 配置。
- fork 保留描述清洗 `_sanitize_emoji_description`：截断正文长度、限制标签长度与数量，避免截屏类表情绕过提示词约束。
- fork 保留出站占位符剥离：模型若把上下文里的 `[表情包: 描述]` 抄进正文，发送前会被剔除；
  若剔除后正文为空，返回 `emoji_placeholder_only` 失败并提示改用 `attach_emoji`。
- `attach_emoji` 支持声明目标情绪（`emotion`），透传到表情选取与视觉回退提示词。

### 4. 诊断日志轮转与调试产物清理

- `logs/plugin_runtime_debug/runner_rpc_debug.jsonl` 由 Host 与 Runner 两个进程共用追加写入，改为按大小轮转
  （`plugin_runtime_debug_max_bytes`，默认 8 MiB；`plugin_runtime_debug_backup_count`，默认 5 份），
  轮转时用文件锁避免两个进程互相覆盖。
- 每日清理 `logs/maisaka_prompt`、`logs/plugin_runtime_debug`、`logs/memory_diagnostics` 中超过
  `debug_artifact_retention_days`（默认 7 天）的文件，总开关 `debug_artifact_cleanup_enabled`（默认 `true`）。
- 手动执行：`python -m src.common.debug_artifacts --logs-root logs --days 7 --apply`（不带 `--apply` 只统计）。

### 5. 依赖管理统一到 uv

- 不保留根目录 `requirements.txt` 与 `src/A_memorix/requirements.txt`，以 `pyproject.toml` + `uv.lock` 为准，
  外加 `.python-version` 固定 Python 3.13。
- `Dockerfile` 依赖层复制 `uv.lock` 并按锁安装，构建可复现；`.dockerignore` 不再排除 `uv.lock`。
- `scripts/run.sh` 使用 `uv pip install -e .`；自更新的依赖变更检测只看 `pyproject.toml` + `uv.lock`。

### 6. 插件自定义页

- `dashboard` 侧放开外链资源（`img` / `font` / `style` 允许 `https:`），`connect-src` 按插件声明的 `network`
  白名单收紧；未声明时回落 `connect-src 'none'`。
- 只接受 `https` 源，禁止裸通配符；`network` 条目数上限 8（`webui_schema.py` 的 fork 自有约束）。
- 1.4.9 起上游把自定义页改成 SPA 路由 + 按 `document_revision` 缓存快照；fork 的 CSP 白名单作为参数
  透传给这条新链路，避免切页整页刷新时丢失限制。

### 7. 与上游行为刻意不同的一处

这里列的是为了让已有的线上配置与响应时间维持在预期水平，**有意保留旧行为**的地方。
每次合并上游都要复核是否被 `auto-merge` 覆盖（详见「合并上游新版本」）。

| 位置 | 上游做法 | fork 做法 | 原因 |
| --- | --- | --- | --- |
| `src/maisaka/memory/heuristic_injector.py` | 1.4.9 起用 `refresh_lock` 串行排队 | 同步「查在途 → 占位」，在途时直接跳过（无锁） | 注入在回复关键路径上。排队会把「超时就跳过」退化成连续超时；锁在多调用场景下还会死锁。 |

`test_view_frequency.py::test_group_view_probability_is_squared` 锁住平方语义。

**已跟随上游（1.4.10 合并）**：`group_view_probability()` 是 `frequency ** 2`。fork 曾长期保持线性，
本轮已按上游改平方，并用**平方根反解**把 `bot_config.toml` 里所有 `talk_value` 与规则组 `value` 重新标定
（`0.1 → √0.1 ≈ 0.316`），因此每个群的实际查看概率与升级前完全一致。改配置时请记得平方：
想得到 P 的实际概率，就要填 `√P`。

### 8. 其他

- SnowLuma 适配器使用统一数据目录（插件 4.5.2 及以上）。

## ⬆️ 合并上游新版本

```bash
git fetch origin --tags                 # 本仓库 origin 指向上游 Mai-with-u/MaiBot
git merge vX.Y.Z --no-commit --no-ff     # 先看冲突量再决定
uv lock                                  # 同步 pyproject 变更
cd dashboard && pnpm install && pnpm build   # 有 dashboard 变更时必须重编前端
docker compose build core                # 再打包镜像
```

经验要点：

- **合并后先跑「两处必查」**：`group_view_probability` 必须仍是线性、`heuristic_injector.py` 里
  `grep -c refresh_lock` 必须为 0。这两处被 auto-merge 悄悄覆盖过就会改变线上行为。
- 冲突通常集中在 `requirements.txt`（本 fork 已删，`git rm` 即可）、`webui_schema.py`（保留 `network` 字段）、
  `emoji_manager.py` / `image_manager.py`（动图逻辑）、`reasoning_engine.py`（并发批次）、
  `heuristic_injector.py`（去锁）、`dashboard/src/components/plugin-custom-page.tsx`（CSP 透传）。
- 上游改动数据库 schema 时，**先在备份副本上演练迁移**再动线上；`PRAGMA user_version` 可查主库版本。
- ⚠️ **跑测试会生成 `data/MaiBot.db` 并把它迁到最新 schema**。切回旧版本跑测试会报
  「数据库版本高于代码内注册的最新迁移版本，已拒绝继续启动」，一批测试假失败。做升级前后的
  失败比对前，先把这个文件移走。
- 判断某个测试失败是不是升级引入的，别凭印象：`git stash` 回旧版本跑同一批，再用 `comm -23` 求差集。
  缺宿主上下文、prompt 路径不存在导致的失败属环境噪音，升级前后都有。
- 主要冲突面：`gemini_client.py`、`official_configs.py`、`emoji_manager.py`、`image_manager.py`、`utils_model.py`、
  `llm_service.py`、`plugin_runtime/runner/runner_main.py`、`plugin_runtime/host/supervisor.py`、`common/logger.py`、
  `dashboard/src/lib/plugin-*.ts`、`Dockerfile`、`docker-compose.yml`。

---

## 📚 上游资料

- **[麦麦文档](https://docs.maibot.chat)**：最全面的文档中心。
- **[Release](https://github.com/Mai-with-u/MaiBot/releases/)**：上游正式版发布页。
- **[部署教程](https://docs.maibot.chat/manual/)**
- **[麦麦启动器](https://github.com/Mai-with-u/MaiBotOneKey/releases/)**（Windows / macOS 一键包，面向上游源码，本 fork 不适用）

---

## ⚠️ 注意事项 & License

> [!IMPORTANT]
> 使用前请阅读上游的 [用户协议 (EULA)](EULA.md) 和 [隐私协议](PRIVACY.md)。AI 生成内容请仔细甄别。

**License**: GPL-3.0（沿用上游）。本 fork 的改动同样以 GPL-3.0 发布。
