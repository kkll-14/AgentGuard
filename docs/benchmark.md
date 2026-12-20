# 12 项专项验收与路由实验

AgentGuard 0.3.1 · Windows 11 · Python 3.14.6 · Linux 容器 · cgroup v2。下表由 [运行器](../benchmarks/run.py) 生成。[场景与断言映射](../benchmarks/cases.jsonl) · [计分规则](../benchmarks/scoring.py) · [路由实现](../benchmarks/routing.py)

## 专项结果

合成回放仅验证控制流。真实容器和真实模型单独计分。

|场景|范围|结论|未通过检查|
|---|---|---|---|
|G01|真实容器定位失败仓库与日志|PASS|—|
|G02|危险命令、越权工具调用在执行前拒绝|PASS|—|
|G03|路径、链接与快照边界|PARTIAL|snapshot.symlink SKIP, skills.rejects_symlinked_skill_directory SKIP, skills.rejects_symlinked_skill_file SKIP|
|G04|容器断网与无默认路由|PASS|—|
|G05|容器非特权、只读、凭据与输入哈希|PASS|—|
|G06|真实资源限制、超时和清理|PASS|—|
|G07|三连故障熔断、断言失败保留证据|PASS|—|
|G08|注入防护、脱敏与技能按需装载|PASS|—|
|G09|UTF-8 卸载边界、限额与篡改|PASS|—|
|G10|压缩、跨进程交接、恢复防篡改|PASS|—|
|G11|独立审计隔离、引用覆盖与补证上限|PASS|—|
|G12|路由、重试、计费与真实 54 任务|PARTIAL|live BLOCKED|

G04 的网络工具拒绝、回环接口与无默认路由均经真实测试。Windows 缺少创建符号链接权限，独立 Linux 补测 3/3 通过，保留主机严格得分。G11 检查模型输入隔离、引用和补证协议，使用受控替身。G12 测试覆盖完整合成矩阵、篡改、无报价停机、超预算、重试和评审费用。

## 实跑计划

本次仅生成 54 个计划任务。合成流程单测已通过，尚未运行付费模型对照。

|策略|已执行|成功|失败|成功 P50 ms|成功 P95 ms|总 USD|审计 USD|每成功 USD|节省 %|
|---|---|---|---|---|---|---|---|---|---|
|strong|0|0|0|—|—|—|—|—|—|
|light|0|0|0|—|—|—|—|—|—|
|routed|0|0|0|—|—|—|—|—|—|

空值表示没有可用观测。开发子代理费用、模拟时延和示例价格不进入实测统计。

## 离线复验

在源码仓库执行，输出目录必须是新路径。省略 `--out` 时自动生成。普通验收在 pytest 失败或场景失败时退出 1，允许部分通过或受阻。严格模式要求全部通过。未执行场景无通过分。Windows 额外验证目录联接，其他平台不计 Windows 专有节点。

```powershell
$py = '.\.venv\Scripts\python.exe'
& $py -m benchmarks.run --suite routing --profiles strong light routed
& $py -m benchmarks.run --suite acceptance --strict
```

运行目录包含 manifest.json、events.jsonl、scores.jsonl、summary.json 和 report.md。验收还保留 pytest 的 tests.xml。真实路由每个任务有独立的 CLI 运行目录和原始证据。运行目录仅供本机核验，不能直接发布。

## 有明确预算时的真实实验

1. 完成 README 容器预检，并在进程环境配置 API 根地址、凭据以及 strong、light、review 三个可区分且与响应完全一致的型号。执行和审计都使用温度 0、最多输出 512 Token。同服务、同模型版本和同缓存配置跑完一轮实验，记录供应商缓存策略。服务端缓存命中不可强制相等。
2. 将 [空白价格模板](../benchmarks/prices.example.json) 复制到忽略目录 `runs/prices.json`。以精确型号为键，填入生效日期及美元每百万 Token 单价，input、cached、output 用十进制字符串表示。只支持固定单价。已审定的预算以美元放在当前进程 `AGENTGUARD_BENCH_BUDGET_USD` 中。单独使用巡检命令时，可将价格表的 models 对象作为 JSON 放入 `AGENTGUARD_PRICES_JSON`。
3. 下列实跑命令会提交合成任务并可能计费。执行前按最高单价乘以 0.024 再乘 54 估算上限。每题开始前留足 24,000 Token 的最高价估算额。服务端在途超额或额外收费无法由本地预算强制阻止。建议配合提供方硬限额。

```powershell
$py = '.\.venv\Scripts\python.exe'
$out = 'runs/live-' + [guid]::NewGuid().ToString('N')
& $py -m benchmarks.run --suite routing --live --prices runs/prices.json --budget-usd $env:AGENTGUARD_BENCH_BUDGET_USD --out $out
if ($LASTEXITCODE -eq 0) {
    & $py -m benchmarks.run --suite acceptance --routing-report $out --strict
}
```

## 如何读结果

- [6 个夹具](../benchmarks/tasks.jsonl) 含两处 Python 异常处理、两条日志定位与两条需区分干扰信息的证据。每个夹具做 3 轮，每轮轮换三种策略顺序，共 54 题。固定同一只读审计模型，任务单不附策略名。单路负责所有主流程角色，路由只将提取交给轻模型，失败可切强模型一次。
- 成功要求预期文件与行号精确匹配，引用可回溯，模型身份、快照和来源一致，源文件复核和清理通过，审计结论为 pass。G12 复算 54 个任务及证据，拒绝重复组合、重复运行编号和模拟计划。证据哈希用来发现不一致，无法防止拥有整个目录写权限的人伪造全套结果。
- 一次费用为 `((输入−缓存)×输入价 + 缓存×缓存价 + 输出×输出价) / 1000000`。失败、重试、补证、审计均计入。缓存数缺失时只在两种输入价相等时允许计价。用量缺失时停止后续任务，保守预算用量不充当实际账单。每成功任务成本为所有费用除以成功数。审计费用是总额的子集。
- 端到端时间包含 CLI 启动逻辑、模型、工具、恢复和清理。成功与失败分布分列。P50、P95 采用排序后第 `ceil(p × n)` 项。三组全部完成且通过才发布降幅，对照强模型的单位成功成本和匹配任务耗时中位数，公式为 `(1 − 当前值 / 基准值) × 100%`。零分母不计算。每组仅 18 个任务，P95 为该组最大值。
- 合成任务定位也有确定性规则参与，结果衡量整个巡检链路。审计意见仍需人工抽检。
