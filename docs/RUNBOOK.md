# 钱盾 · 圆桌 · 运维应急手册（RUNBOOK）

> 常见故障排查 + 健康检查 + 数据维护 + 紧急操作。
> 配套文档：[LAUNCH.md](LAUNCH.md) · [AGENTS.md](../AGENTS.md) · [API.md](API.md)

---

## 1. 快速启动

### 1.1 本地开发启动

```powershell
# Windows PowerShell — 先激活 venv
$env:Path = ".\.venv\Scripts;$env:Path"

# 配置环境变量
cp .env.example .env
# 编辑 .env，至少填一个 LLM API key（DASHSCOPE_API_KEY / DEEPSEEK_API_KEY 等）

# 构建数据缓存（首次启动必须）
python -m advanced_trading_agent.data_agent.build_cache --date 2026-08-07

# 启动 Web console（唯一对外入口）
python -m advanced_trading_agent.web.console --host 127.0.0.1 --port 8766
```

```bash
# macOS / Linux
source .venv/bin/activate
cp .env.example .env && vim .env
python -m advanced_trading_agent.data_agent.build_cache --date $(date +%F)
python -m advanced_trading_agent.web.console --host 127.0.0.1 --port 8766
```

### 1.2 Docker 部署

```bash
# 单容器
docker build -t qiandun/console:1.0.0 .
docker run -d \
  --name qiandun-console \
  -p 8766:8766 \
  -e DASHSCOPE_API_KEY="$DASHSCOPE_API_KEY" \
  -v /data/ata-cache:/app/data/cache \
  -v /data/ata-results:/app/data/results \
  qiandun/console:1.0.0

# Docker Compose（推荐）
docker compose up -d
```

### 1.3 环境变量配置

| 变量 | 必填 | 说明 |
|------|------|------|
| `ATA_LLM_PROVIDER` | 否 | LLM 供应商，默认 `qwen`。可选：`minimax` / `deepseek` / `openai` / `kimi` / `glm` / `anthropic` |
| `ATA_LLM_MODEL` | 否 | 模型名，默认 `qwen-flash` |
| `DASHSCOPE_API_KEY` | **至少一个** | 通义千问 API key |
| `DEEPSEEK_API_KEY` | 至少一个 | DeepSeek API key |
| `MINIMAX_API_KEY` | 至少一个 | MiniMax API key |
| `OPENAI_API_KEY` | 至少一个 | OpenAI API key |
| `ANTHROPIC_API_KEY` | 至少一个 | Anthropic API key |
| `ATA_DATA_CACHE_DIR` | 否 | 缓存目录，默认 `./data/cache` |
| `ATA_RESULTS_DIR` | 否 | 结果目录，默认 `./data/results` |
| `ATA_WEB_HOST` | 否 | 监听地址，默认 `127.0.0.1` |
| `ATA_WEB_PORT` | 否 | 监听端口，默认 `8766` |
| `ATA_LLM_CIRCUIT_THRESHOLD` | 否 | LLM 熔断阈值（连续失败次数），默认 `5` |
| `ATA_LLM_CIRCUIT_RESET` | 否 | 熔断恢复秒数，默认 `60` |
| `ATA_LLM_TIMEOUT_SECONDS` | 否 | LLM 单次调用超时，默认 `60` |
| `TUSHARE_TOKEN` | 否 | Tushare Pro token（增强数据源） |

> **v7 变更**：`ATA_WEB_AUTH_TOKEN` 已删除。生产环境必须通过反向代理（nginx / Caddy / LB）做 TLS + 鉴权。

---

## 2. 健康检查

### 2.1 `/healthz` — 存活探针（Liveness）

```bash
curl http://127.0.0.1:8766/healthz
# → {"ok": true}
```

- **始终返回 200**。仅在进程崩溃时才会失败。
- K8s liveness 探针：失败则重启 Pod。
- 无速率限制、无外部 IO。

### 2.2 `/readyz` — 就绪探针（Readiness）

```bash
curl http://127.0.0.1:8766/readyz
```

**正常响应（200）**：
```json
{
  "ok": true,
  "checks": {
    "memory": {"ok": true, "detail": null},
    "cache":  {"ok": true, "detail": null},
    "llm":    {"ok": true, "detail": null}
  }
}
```

**降级响应（503）**：
```json
{
  "ok": false,
  "checks": {
    "memory": {"ok": true,  "detail": null},
    "cache":  {"ok": false, "detail": "cache dir not writable: [Errno 13] Permission denied"},
    "llm":    {"ok": true,  "detail": null}
  }
}
```

**三个探针说明**：

| 探针 | 检查内容 | 失败原因 |
|------|----------|----------|
| `memory` | 记忆目录（`~/.advanced_trading_agent/`）可写 | 磁盘满 / 权限不足 / 路径配置错误 |
| `cache` | 数据缓存目录（`ATA_DATA_CACHE_DIR`）可写 | 目录不存在且无法创建 / 权限不足 |
| `llm` | LLM provider + model 已配置 | `.env` 未配置 `ATA_LLM_PROVIDER` 或 `ATA_LLM_MODEL` |

> **注意**：`llm` 探针**不会**实际调用 LLM API（避免产生费用），仅检查配置是否就绪。

### 2.3 解读健康检查

- `/healthz` 返回非 200 → 进程已死，需要重启。
- `/readyz` 返回 503 → 查看 `checks` 中哪个探针 `ok: false`，按 detail 修复。
- `/readyz` 的探针有 1 秒超时，超时报 `ok: false` + 超时详情。

---

## 3. 常见故障排查

### 3.1 服务无法启动

**症状**：`python -m advanced_trading_agent.web.console` 报错退出。

| 原因 | 诊断 | 修复 |
|------|------|------|
| 端口占用 | `OSError: [Errno 98] Address already in use` | `netstat -ano \| findstr 8766`（Windows）或 `lsof -i :8766`（Linux），kill 占用进程或改 `ATA_WEB_PORT` |
| 依赖缺失 | `ModuleNotFoundError: No module named 'xxx'` | `pip install -e ".[dev,data,autogen]"` 重新安装 |
| Python 版本不对 | `SyntaxError` 或 `TypeError` | 确认 Python 3.11+：`python --version` |
| SSL DLL 缺失（Windows） | `ImportError: _ssl` | 不要用系统 Python，确保 venv 激活：`$env:Path = ".\.venv\Scripts;$env:Path"` |
| .env 未配置 | 启动日志 WARNING | `cp .env.example .env` 并填写至少一个 LLM API key |

### 3.2 LLM API 超时/失败

**症状**：请求长时间无响应，或返回 LLM 相关错误。

**诊断步骤**：

1. **检查 API key**：
   ```bash
   curl http://127.0.0.1:8766/api/v1/system/llm-config
   # 查看 active_provider 和 api_key_masked
   ```

2. **检查熔断器状态**：
   - 日志中搜索 `circuit breaker → open` — 如果熔断器已打开，LLM 调用会被直接拒绝
   - 熔断器配置：`ATA_LLM_CIRCUIT_THRESHOLD`（默认 5 次连续失败触发）
   - 恢复时间：`ATA_LLM_CIRCUIT_RESET`（默认 60 秒后进入 half-open）

3. **检查 provider 配置**：
   ```bash
   # 确认 .env 中 ATA_LLM_PROVIDER 和 ATA_LLM_MODEL 一致
   # 例如：ATA_LLM_PROVIDER=qwen + DASHSCOPE_API_KEY=sk-xxx
   ```

4. **检查超时**：
   - `ATA_LLM_TIMEOUT_SECONDS`（默认 60 秒）
   - 日志中搜索 `LLM timeout` 或 `TimeoutError`

**修复**：
- API key 无效 → 重新获取并更新 `.env`
- 熔断器打开 → 等待 `ATA_LLM_CIRCUIT_RESET` 秒自动恢复，或重启服务
- 持续超时 → 增大 `ATA_LLM_TIMEOUT_SECONDS` 或切换 provider

### 3.3 数据源不可用

**症状**：数据采集失败，前端显示 degraded 状态。

**供应商回退链**（优先级从高到低）：

```
mootdx → akshare → baostock → local cache → HTTP fallbacks (efinance / tushare)
```

| 数据源 | 覆盖范围 | 失败特征 | 处理 |
|--------|----------|----------|------|
| mootdx | 实时行情 | 连接超时 | 自动回退到 akshare |
| akshare | 板块/指数/ETF | 反爬限制 | 自动回退到 baostock |
| baostock | 日线/复权 | 登录失败/查询超时 | 使用本地缓存 |
| tushare | 增强数据（需 token） | 积分不足/API 限流 | 设置 `TUSHARE_TOKEN` 或忽略 |
| efinance | 板块资金流 | 接口变更 | 等待修复或使用缓存 |

**诊断**：
- 日志中搜索 `vendor_fallback` — 查看供应商切换记录
- 前端数据采集面板（右上角数据状态点）显示当前供应商和失败信息

### 3.4 缓存损坏

**症状**：分析结果异常、数据不一致、`JSONDecodeError`。

**清除缓存**：
```powershell
# Windows
Remove-Item -Recurse -Force data\cache\*
Remove-Item -Recurse -Force data\results\*

# Linux / macOS
rm -rf data/cache/* data/results/*
```

**重建缓存**：
```bash
python -m advanced_trading_agent.data_agent.build_cache --date 2026-08-07
```

> 重建耗时 3-6 分钟（efinance 板块扫描 × 60 + baostock 日线 + akshare 涨停）。

### 3.5 内存溢出

**症状**：进程 OOM 被 kill，或系统卡顿。

**缓解措施**：
- 减小 `topN` 参数（扫描板块数量）
- 定期清除旧缓存：`data/cache/` 下的历史日期文件
- Docker 部署时设置内存限制：`docker run --memory=2g ...`
- 如频繁 OOM，检查是否有并发请求过多导致内存堆积

**重启策略**：
```bash
# Docker Compose 已配置 restart: unless-stopped
docker compose restart

# 手动重启
python -m advanced_trading_agent.web.console --host 127.0.0.1 --port 8766
```

### 3.6 圆桌分析失败

**症状**：请求返回错误或 NEUTRAL 结论，日志中有圆桌相关异常。

**诊断步骤**：

1. **检查日志**：
   ```bash
   # 搜索圆桌错误
   grep -i "roundtable.*error\|roundtable.*fail" web-server.log
   # 搜索 Agent 异常
   grep -i "agent.*error\|agent.*reject" web-server.log
   ```

2. **降级行为**：
   - LLM 调用失败 → 对应 Agent 输出标记 `needs_review=True`，降级到中性结论
   - 圆桌未收敛 → 返回带 `error_code` 的 fallback result（不抛异常）
   - 任一 evidence Agent 报 `stance=neutral` + `data_status=insufficient` → 最终裁定强制 NEUTRAL（ADR-0011）

3. **常见原因**：
   - LLM API 不可用（见 §3.2）
   - 数据不足（见 §3.3）
   - Agent spec 配置错误（检查 `agents/specs.py`）

---

## 4. 数据维护

### 4.1 缓存重建

```bash
# 重建指定日期的缓存
python -m advanced_trading_agent.data_agent.build_cache --date 2026-08-07

# 查看缓存进度（SSE 流式输出）
# Web console 前端「数据采集」面板实时显示进度
```

### 4.2 数据目录结构

```
data/
├── cache/                  # 数据缓存（build_cache 生成）
│   ├── board_index.json    # 板块索引
│   ├── daily/              # 日线数据（Parquet）
│   ├── factors.json        # 因子数据
│   ├── sector_rotation_*.json  # 板块轮动
│   ├── limit_up_tiers_*.json   # 涨停梯队
│   ├── news_*.json         # 新闻缓存
│   ├── capital_flow_*.json # 资金流
│   └── ...
├── results/                # 分析结果
│   └── local_cache/        # 本地缓存结果
├── memory/                 # 记忆存储
│   └── memory.jsonl        # 延迟反思日志
├── idempotency/            # POST 幂等键
└── smoke/                  # 烟测数据
```

### 4.3 手动触发数据刷新

通过 Web API 触发：
```bash
# 触发数据刷新（SSE 流式返回进度）
curl -N http://127.0.0.1:8766/api/v1/data/refresh?date=2026-08-07
```

通过前端：右上角「数据采集」面板 → 点击刷新按钮。

---

## 5. 日志查看

### 5.1 日志位置

| 场景 | 日志文件 |
|------|----------|
| 本地开发（前台运行） | 标准输出（终端） |
| 本地开发（后台运行） | `web-server.log` / `web-server.err` |
| Docker | `docker logs qiandun-console` |
| Docker Compose | `docker compose logs -f console` |

### 5.2 关键日志格式

```
# 标准日志
2026-08-07 10:30:15 INFO [web.console] Server started on 127.0.0.1:8766
2026-08-07 10:31:02 WARNING [llm.client] circuit breaker → open (failures=5)
2026-08-07 10:31:03 ERROR [data_agent.collector] baostock query timeout: 000001.SZ

# 带 request_id 的日志（v1 启用后）
2026-08-07 10:30:15 INFO [web.console] request_id=abc123 method=POST path=/api/v1/chat duration=2.3s status=200
```

### 5.3 常用 grep 命令

```bash
# 查看所有错误
grep -i "error\|ERROR" web-server.log

# 查看 LLM 相关日志
grep -i "llm\|circuit\|breaker" web-server.log

# 查看供应商回退
grep "vendor_fallback\|vendor.*fail" web-server.log

# 查看圆桌决策
grep -i "roundtable\|moderator\|final_decision" web-server.log

# 查看硬风控触发
grep -i "hard_risk\|veto\|risk.*block" web-server.log

# 查看 NEUTRAL 决策路径
grep -i "neutral\|data_status.*insufficient" web-server.log

# 按 request_id 追踪请求
grep "request_id=abc123" web-server.log

# 查看启动日志
grep -i "started\|startup\|ready" web-server.log
```

---

## 6. 紧急操作

### 6.1 服务重启

```powershell
# Windows — 找到并杀掉进程，重新启动
Get-Process python | Where-Object { $_.CommandLine -like "*web.console*" } | Stop-Process -Force
python -m advanced_trading_agent.web.console --host 127.0.0.1 --port 8766
```

```bash
# Docker
docker compose restart
# 或
docker stop qiandun-console && docker start qiandun-console
```

### 6.2 清除所有缓存

```powershell
# Windows
Remove-Item -Recurse -Force data\cache\*
Remove-Item -Recurse -Force data\results\*
Remove-Item -Recurse -Force data\idempotency\*

# 重建
python -m advanced_trading_agent.data_agent.build_cache --date 2026-08-07
```

```bash
# Linux / macOS
rm -rf data/cache/* data/results/* data/idempotency/*
python -m advanced_trading_agent.data_agent.build_cache --date $(date +%F)
```

### 6.3 回滚到上一个版本

```bash
# Git 回滚
git checkout v1.0.0-previous   # 替换为实际 tag
pip install -e ".[dev,data,autogen]"
python -m advanced_trading_agent.web.console --host 0.0.0.0 --port 8766

# Docker 回滚
docker stop qiandun-console
docker run -d --name qiandun-console \
  -p 8766:8766 \
  -e DASHSCOPE_API_KEY="$DASHSCOPE_API_KEY" \
  qiandun/console:1.0.0-previous
```

**回滚后必做**：
1. 在 `CHANGELOG.md` 标记 `REVERTED`
2. 写 post-mortem（`docs/INCIDENTS/YYYY-MM-DD-xxx.md`）
3. 更新本手册补充应对方案

---

**最后更新**：2026-08-07
**配套**：[LAUNCH.md](LAUNCH.md) · [AGENTS.md](../AGENTS.md) · [API.md](API.md)
