# CI 与提交规范

> 适用仓库：聆心（auralheart）· 任务 T0-5
> 本文说明本地质量检查、pre-commit、GitHub Actions CI 的用法与远程仓库接入后的注意事项。

## 1. 总览

| 层 | 工具 | 配置文件 |
|---|---|---|
| 前端 lint / 格式 | ESLint 9 + Prettier 3 | `apps/desktop/eslint.config.js`、`apps/desktop/.prettierrc.json` |
| 前端类型 / 测试 / 构建 | TypeScript、Vitest、Vite | `apps/desktop/tsconfig.json`、`apps/desktop/package.json` |
| 后端 lint / 格式 | Ruff | `services/core/pyproject.toml` 的 `[tool.ruff*]` |
| 后端类型 / 测试 | Mypy、pytest | `services/core/pyproject.toml` 的 `[tool.mypy]`、`[tool.pytest.ini_options]` |
| 提交门禁 | pre-commit（本地 hook） | `.pre-commit-config.yaml` |
| 持续集成 | GitHub Actions | `.github/workflows/ci.yml` |

CI 只做 lint、typecheck、test、build 冒烟，**不含任何部署或发布步骤**。

## 2. 首次准备

需要：Node.js 20+（本机实测 26，CI 固定 22 LTS）、Python 3.11、[uv](https://docs.astral.sh/uv/)。

```powershell
# 前端依赖（必须用 ci，保证与 package-lock.json 完全一致）
cd apps/desktop
npm ci

# 后端依赖（dev 组含 pytest / ruff / mypy / pyyaml）
cd ../../services/core
uv sync
```

## 3. 本地质量检查

### 3.1 前端（在 `apps/desktop` 下）

| 目的 | 命令 |
|---|---|
| ESLint | `npm run lint` |
| 类型检查 | `npm run typecheck`（即 `tsc --noEmit`） |
| 单元测试 | `npm test`（即 `vitest run --passWithNoTests`） |
| 构建冒烟 | `npm run build`（先 typecheck 再 `vite build`） |
| 格式检查 / 自动修复 | `npm run format:check` / `npm run format` |

说明：

- `npm test` 带 `--passWithNoTests`，所以新增/删除测试都不会让空套件报错；一旦有 `*.test.ts(x)` 就会真实执行。
- 构建只做 **Web 产物**（`dist/`）冒烟；Tauri 安装包（`tauri build`）需要 Rust 与系统依赖，耗时且不属于 PR 门禁，见 §7。
- `npm run build` 与 CI 的 `typecheck + vite build` 等价。

### 3.2 后端（在 `services/core` 下）

| 目的 | 命令 |
|---|---|
| Ruff lint | `uv run ruff check .` |
| Ruff 格式检查 | `uv run ruff format --check .` |
| Mypy | `uv run mypy .` |
| pytest | `uv run pytest -q` |
| 自动修复 lint / 格式化 | `uv run ruff check --fix .` / `uv run ruff format .` |

也可以在仓库根目录用 `--project` 指定后端工程：

```powershell
uv run --project services/core ruff check services/core
uv run --project services/core mypy --config-file services/core/pyproject.toml services/core
```

## 4. pre-commit

### 4.1 安装

任选其一（本机实测均可用）：

```powershell
uv tool install pre-commit   # 安装为全局命令 pre-commit
uvx pre-commit --version     # 或每次用 uvx 临时运行，不安装
```

然后在**仓库根目录**安装 git hook：

```powershell
pre-commit install
# 或者：uvx pre-commit install
```

### 4.2 手动运行

```powershell
pre-commit run --all-files       # 全仓检查（首次接入/改配置后跑）
pre-commit run                   # 只检查已暂存文件（git commit 时也会自动跑）
pre-commit run ruff -a           # 只跑某个 hook
```

自动修复类 hook（行尾空白、文件尾换行、ruff、prettier、eslint）修改文件后会返回失败，这是正常行为：
把修改后的文件重新 `git add`，再执行一次即可。

### 4.3 hook 清单

| hook | 作用 | 自动修复 |
|---|---|---|
| `trailing-whitespace` | 删除行尾空格/制表符 | 是 |
| `end-of-file-fixer` | 保证文件以恰好一个换行结尾 | 是 |
| `check-merge-conflict` | 拦截未解决的 `<<<<<<<` / `>>>>>>>` | 否 |
| `check-added-large-files` | 拦截超过 1 MB 的提交文件 | 否 |
| `check-yaml` | 校验 YAML 可解析 | 否 |
| `ruff` | Python lint（E/F/I/B/UP/SIM） | 是（`--fix`） |
| `ruff-format` | Python 格式化 | 是 |
| `eslint` | 前端 TS/TSX lint | 是（`--fix`） |
| `prettier` | 前端 TS/TSX/JSON/CSS/HTML 格式化 | 是 |

### 4.4 为什么全部用本地 hook

当前开发机访问 GitHub 超时（`git ls-remote https://github.com/...` 连接被重置），无法拉取
`pre-commit/pre-commit-hooks`、`astral-sh/ruff-pre-commit` 等远端 hook 仓库。因此本配置
**不使用远端 hook 仓库**，统一用 `repo: local` + `language: system`：

- Python 工具走 `uv run --project services/core`；
- 前端工具走 `npm --prefix apps/desktop exec`；
- 基础文件卫生由 `scripts/pre_commit/hygiene.py` 实现（跨平台、离线）。

这样 `pre-commit run --all-files` 在本机可真实跑通，不依赖 GitHub。
若以后网络允许、希望换回官方 hook 仓库，可把对应条目替换为：

```yaml
- repo: https://github.com/pre-commit/pre-commit-hooks
  rev: v5.0.0
  hooks: [trailing-whitespace, end-of-file-fixer, check-yaml, check-merge-conflict, check-added-large-files]
- repo: https://github.com/astral-sh/ruff-pre-commit
  rev: v0.17.7
  hooks: [ruff, ruff-format]
```

替换后必须重新跑一次 `pre-commit run --all-files` 验证。

## 5. CI 做什么

`.github/workflows/ci.yml` 在 `push` 与 `pull_request` 时触发；同一分支/PR 的新提交会通过
`concurrency` 取消旧运行。

| job | 内容 |
|---|---|
| `frontend` | Node 22 + `npm ci` → `npm run lint` → `npm run typecheck` → `npm test` → `npx --no-install vite build` |
| `backend` | Python 3.11 + `astral-sh/setup-uv` → `uv sync --frozen` → `uv run ruff check .` → `uv run ruff format --check .` → `uv run mypy .` → `uv run pytest -q` |
| `rust` | Rust stable + rustfmt/clippy（另装 Tauri 2 的 Linux 系统依赖）→ `cargo fmt --check` → `cargo clippy -- -D warnings` → `cargo test`（`apps/desktop/src-tauri`） |
| `ci`（汇总） | 依赖 frontend/backend/rust 三个 job，`if: always()`；任一失败则汇总失败。建议作为分支保护的 required check |

要点：

- 后端使用 `uv sync --frozen`，**以 `services/core/uv.lock` 为准**；改了 `pyproject.toml` 必须在本机
  `uv sync` 并提交更新后的 `uv.lock`，否则 CI 会因锁文件过期失败。
- 前端使用 `npm ci`，以 `package-lock.json` 为准；改了 `package.json` 必须提交更新后的锁文件。
- CI 里显式跑 `tsc --noEmit` 与 `vite build` 两个独立步骤，便于从失败步骤直接定位问题。
- 只有 CI 通过才可合并；不合并时不要绕过检查（`--no-verify` 仅限紧急本地提交，且事后补跑）。

## 6. 远程仓库接上后要做什么

1. **确认默认分支名**：workflow 的 `push` 当前监听所有分支，`concurrency` 按 `github.ref` 分组；
   若团队只想在 `main` 上跑 push，可加 `push: branches: [main]`（PR 仍会全跑）。
2. **设置分支保护**：把 `CI 汇总`（job id `ci`）设为 required status check，禁止直接 push 默认分支。
3. **首次 push 后看真实运行结果**：当前仓库没有远程、本机也没有 GitHub CLI，CI **从未在 GitHub 上
   真正执行过**；第一次 push 后必须检查 Actions 日志，确认 `actions/checkout`、`setup-node`、
   `setup-uv`、`setup-python` 的版本可用（action 大版本可能随 GitHub 更新）。
4. **缓存**：`setup-node` 缓存 npm、`setup-uv` 缓存 uv；缓存 key 绑定各自锁文件，锁文件变化会失效重建。
5. **网络与镜像**：GitHub Actions runner 直连 npm/PyPI 一般无障碍；若组织要求走镜像，在
   `setup-node` / `setup-uv` 的环境变量里配置，不要把私有镜像地址写进仓库。
6. **密钥**：当前 CI 不需要任何 secret。以后加部署/签名时才引入，且只放在 GitHub Secrets，禁止明文入仓。
7. **PR 模板**：按任务拆分表要求，PR 描述需含验收步骤与测试结果；建议在分支保护中同时要求 review。
8. **pre-commit 与 CI 保持一致**：CI 跑 `ruff format --check`，本地 hook 用 `ruff format` 自动修复，
   不要只跑 `ruff check` 就提交，否则会因格式问题挂 CI。
9. **行尾换行**：仓库当前 `core.autocrlf=true`（Windows 工作区 CRLF、库内 LF）。Ruff/Prettier 的
   `endOfLine` 已按自动识别配置；新增文件不要手动混用 CRLF/LF。

## 7. 已知风险与待办

- **CI 未真实运行**：无远程仓库、无 GitHub CLI，本文与 workflow 仅经过本地 YAML 解析与逐条命令
  复跑；首次接入远程后必须人工确认 Actions 全绿。
- **Node 版本差异**：本机 Node 26，CI 固定 Node 22 LTS；若未来依赖要求更高版本，需同步修改
  workflow 与 `engines` 声明。
- **Tauri/Rust**：`cargo fmt/clippy/test` 已进 CI（`rust` job，T0-5c）；完整 `tauri build` 打包
  仍耗时且需签名等配置，等打包任务（T8-1）再评估是否加独立 job。
- **GitHub 不可达时的 pre-commit**：本机用本地 hook 方案；换官方 hook 仓库需要能访问 GitHub。
- **依赖安全告警**：`npm audit` 报告 3 个 dev 依赖告警（1 moderate + 2 critical，来自 Vitest 3 的
  传递依赖 `@vitest/mocker` / `tinypool`，涉及测试运行时，不进入前端产物）。修复需升级到 Vitest 5
  并连带升级 Vite，留待依赖升级任务处理；不要直接 `npm audit fix --force`。

## 8. 常用命令速查

```powershell
# 一次性全量自检（仓库根目录）
uvx pre-commit run --all-files

# 前端
cd apps/desktop
npm ci
npm run lint
npm run typecheck
npm test
npm run build

# 后端
cd services/core
uv sync
uv run ruff check .
uv run ruff format --check .
uv run mypy .
uv run pytest -q
```
