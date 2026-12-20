# AgentGuard

**面向代码仓库和日志的只读审计 Agent Harness** · Python 3.12+ · Docker · OpenTelemetry · v0.3.1

给定一个本地目录，AgentGuard 从受限快照中定位异常，按策略在断网容器内运行测试，输出带文件、行号与证据引用的 Markdown 报告。模型只能提出检索请求。宿主在每次调用前检查权限与预算，并在调用后记录证据、脱敏和清理结果。

[快速体验](#快速体验) · [容器实测](#容器实测) · [执行链](#执行链) · [12 项验收](docs/benchmark.md) · [独立审计](src/agentguard/review.py)

## 快速体验

用 [uv](https://docs.astral.sh/uv/) 安装锁定依赖，在仓库根目录运行以下命令。两个回放仅使用内置合成样本，无需 Docker 或模型密钥。

```bash
uv sync --frozen
uv run --frozen python benchmarks/replay_day3.py
uv run --frozen python benchmarks/replay_day4.py
```

第一条回放演示如何从失败断言追到实现。程序打印报告路径，打开后能看到三条相互印证的证据。

```text
evidence/004.json   tests/test_total.py:6   AssertionError: -1 != 5
evidence/003.json   calculator.py:2         return left - right
evidence/005.json   tests/test_total.py:6   self.assertEqual(total(2, 3), 5)
```

第二条回放在两个进程间交接同一任务，验证已完成的工具不会重复执行。可对照输出目录中的 `HANDOFF.md`、`task.json`、`review.json` 和 `report.md` 检查交接与审计过程。正式 `audit` 命令始终要求 Docker，默认 `offline` 模式不调用外部模型。

## 已验证的边界

| 验证 | 结果 |
|---|---|
| 单元与集成回归 | Windows 259 项通过、3 项跳过。跳过的符号链接测试在独立 Linux 容器中 3/3 通过 |
| Docker 集成 | [4 项真实测试](tests/integration/test_docker.py)全部通过，覆盖异常定位、隔离配置、资源上限、超时与清理 |
| 追踪 | Langfuse 4.101.0 实测入库与跨进程读回。端点不可用时仍保留本地事件和报告 |
| [12 项专项验收](docs/benchmark.md) | 10 项通过，2 项部分验证。Windows 符号链接权限与真实模型计费对照仍待补齐 |

## 容器实测

以下示例使用 PowerShell。请先启动 Linux Docker 引擎，并确认终端可运行 `docker version`。

需要本机 Linux Docker 引擎、cgroup v2 以及允许挂载临时目录的环境。Windows 使用本机 Docker Engine 命名管道。Dockerfile 固定了 Python 3.14 slim-bookworm 的多架构摘要，构建上下文仅为 docker 目录。首次构建可能下载基础镜像。只使用自行构建和审核的镜像，运行时传入完整本机镜像 ID。不要将被审仓库构建为巡检镜像。

```powershell
$py = '.\.venv\Scripts\python.exe'
$guard = '.\.venv\Scripts\agentguard.exe'
docker build --network=none -t agentguard-local:0.3.1 .\docker
if ($LASTEXITCODE) { throw '镜像构建失败' }
$env:AGENTGUARD_IMAGE = docker image inspect --format '{{.Id}}' agentguard-local:0.3.1
& $guard doctor
if ($LASTEXITCODE) { throw '容器运行条件未满足' }
& $guard audit tests/fixtures/failing_repo --profile offline
& $guard audit tests/fixtures/logs --profile offline
$env:AGENTGUARD_REQUIRE_DOCKER = '1'
& $py -m pytest tests/integration -q
```

两条合成审计均应返回 1，表示发现异常。强制 Docker 模式下，引擎或镜像缺失会使集成用例失败。固定镜像只包含标准库，测试发现采用 `tests/test_*.py` 和 unittest。缺失项目依赖会留下工具故障记录。禁止在被审目录运行安装命令或宿主测试。

| 退出码 | 含义 |
|---|---|
| 0 | 本轮检查完成且无发现，或预检成功 |
| 1 | 发现断言失败、静态或日志线索 |
| 2 | CLI 参数错误 |
| 3 | 策略或输入被拒绝 |
| 4 | Docker、Linux 容器或镜像前提不满足 |
| 5 | 未完整执行、预算不足、模型故障或清理核验失败 |
| 6 | 已交接。使用相同输出目录执行 resume，保留当前运行编号 |

## 执行链

```mermaid
flowchart LR
    A[CLI 与引擎预检] --> B[限量快照]
    B --> K[选择可信技能并加载正文]
    K --> C[规则或模型规划]
    C --> D[预算和 PreToolUse]
    D -->|拒绝| E[记录规则编号]
    D -->|许可| F[一次性 Linux 容器]
    F --> G[PostToolUse 与脱敏卸载]
    G --> L[上下文压缩与交接]
    L -->|恢复后核验| D
    G --> H{失败或需要补查}
    H -->|允许补查| D
    H -->|停止| I[清理和源文件复核]
    E --> I
    I --> J[审计报告]
    G -->|完成计划| R[独立审计任务]
    R --> I
```

| 模块 | 职责与边界 |
|---|---|
| [执行循环](src/agentguard/harness/runner.py) | 根据文件类型构建计划。模型最多提议三个检索动作。断言失败后最多追加两次已知测试路径的局部读取 |
| [预算](src/agentguard/harness/budget.py) | 12 次工具尝试、180 秒任务预算、连续 3 次执行故障熔断。拒绝消耗步数并保持故障数。执行成功或有效测试发现清零 |
| [权限](src/agentguard/hooks/pre_tool.py) | 拒绝优先、精确允许、其余拒绝。策略文件只能收紧内置工具集合，模型仅能提议 read_file 和 search_text |
| [快照](src/agentguard/sandbox/snapshot.py) | 限制 4096 个目录项、512 个文件、单件 1 MiB、输入共 16 MiB。拒绝链接、重解析点、硬链接及特殊文件。只收已知 UTF-8 文本，跳过敏感路径和可能因脱敏改变含义的 Python 文件 |
| [容器执行器](src/agentguard/sandbox/docker_runner.py) | 每次调用新容器，断网、非 root、只读根文件系统、只读 /src、32 MiB 临时区，1 核、512 MiB、64 进程，默认 30 秒。合并输出限 128 KiB，超限中止。按运行标签复核清理 |
| [模型路由](src/agentguard/models/router.py) | 规划和建议走强模型，提取走轻模型，轻模型故障允许切换一次。最多 6 次请求与 24000 Token 预算，用量缺失时保守记账 |
| [OTLP](src/agentguard/tracing/exporter.py) | 分段导出、最多 4 个在途批次、部分拒收检查和本地降级 |
| [计费](src/agentguard/models/pricing.py) | 按实际型号、缓存和逐次请求用量记账，缺少依据时返回空值 |
| [报告](src/agentguard/report.py) | 按运行编号、来源、快照及 SHA-256 校验证据。只读日志保留异常线索，不自动改动源码 |

## 模型配置

`offline` 不依赖模型服务。`strong` 和 `light` 使用对应单模型，`routed` 要求配置不同的强弱型号。仅使用进程环境变量，不自动加载目标仓库内的文件。见 [.env.example](.env.example)。

- `AGENTGUARD_BASE_URL` 为 OpenAI 兼容 API 根地址，包含服务所需的版本前缀。除回环地址外要求 HTTPS。
- `AGENTGUARD_API_KEY` 只交给宿主模型客户端。不要在报告、命令历史或仓库中存放真实凭据。
- `AGENTGUARD_STRONG_MODEL` 和 `AGENTGUARD_LIGHT_MODEL` 指定服务返回的精确模型名。
- 使用联网模式前，先确认允许向选定供应商发送文件名及脱敏的证据片段。脱敏采用有限规则，仍可能包含业务信息。调用可能产生费用。

```powershell
& $guard audit tests/fixtures/failing_repo --profile routed
```

## 交接与复核

```powershell
& $guard audit tests/fixtures/logs --profile offline --context-bytes 12288 --out runs
# 仅在返回 6 时使用，替换为 HANDOFF.md 中的实际编号
& $guard resume ag_这里填32位编号 --out runs
```

[技能目录](skills) 只从安装包或本工程固定路径读取。超过 2,048 字节的工具文本在脱敏后落盘。工具上下文达到 70% 时压缩，达到 80% 时交接。[恢复入口](src/agentguard/handoff.py) 核对检查点签名、源文件快照、镜像、策略、技能与证据。请将输出目录设为当前用户独占并保护 `.handoff.key`。

联网模式下可额外配置 `AGENTGUARD_REVIEW_MODEL`。复核使用同一服务上的独立型号和新会话，仅发送任务目标、验收规则、待审发现、修复建议和相对引用对应的脱敏证据节选。缺少独立型号时记录 `not_reviewed`。离线巡检不会调用评审模型。命令退出码表示执行结果，审计意见单列于 manifest.json 的 review 字段。

## 运行证据与局限

每次成功进入巡检流程后，默认在 `runs/<run_id>/` 生成 `manifest.json`、`events.jsonl`、`usage.json`、`report.md` 与 `evidence/`。输出目录须位于被审目录外。如预检失败会直接返回 4，不读目标、不创建运行产物。运行产物、虚拟环境和凭据由 Git 忽略。

首版只做有限文本巡检，包括日志错误定位、Python 裸 except 忽略异常的规则检查及定点读取。无法覆盖全部语言和依赖。断言结果是来自受检程序的观察值，恶意代码可能伪造输出。报告哈希用于检查一致性，无法替代外部签名。任务预算在步骤边界和执行器中检查，清理及阻塞中的系统调用可能额外耗时。只审计静止的输入目录，避免并发更换文件或挂载点。

当前采用本地 Agent Card 和 Task JSON 契约。完整 A2A 网络互操作未实现。可选 OTLP 使用事件白名单，默认关闭。

验收与基准程序要从源码仓库运行。严格验收使用 `--suite acceptance --strict`。默认路由命令仅生成计划，实跑需要显式预算、三种不同型号、审核后的价格和 Docker。见 [Benchmark](docs/benchmark.md)。

## Langfuse 追踪

设置 `AGENTGUARD_LANGFUSE_ENABLED=true`，并按 [.env.example](.env.example) 在进程环境中配置地址和项目密钥。会话以 `run_id` 关联，每次恢复独立生成 Trace。仅在真实容器巡检完成一段后发送白名单事件，排查时可对照本地 `events.jsonl`。导出器同时校验 OTLP Protobuf 响应和 Langfuse 队列回执。实际入库可用 [Observations API](https://langfuse.com/faq/all/deprecated-api-migration) 按会话核对。

## 构建与参考

```powershell
uv lock --check
uv pip check --python $py
.\.venv\Scripts\ruff.exe check src docker tests/unit tests/integration benchmarks
uv build --wheel
```

构建产物包含 CLI 和默认策略。Dockerfile、容器入口和合成样例位于源码仓库内。容器配置参考 [Docker SDK 容器接口](https://docker-py.readthedocs.io/en/stable/containers.html) 和 [Docker 资源限制说明](https://docs.docker.com/engine/containers/resource_constraints/)。基础镜像摘要取自 [Docker Hub 官方 Python 标签](https://hub.docker.com/v2/repositories/library/python/tags/3.14-slim-bookworm)。
