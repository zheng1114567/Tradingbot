# 钱盾 · 圆桌 · 上线手册（LAUNCH）

> 上线前的 check-list + 上线步骤 + 灰度 + 回滚。
> 配套文档：[AGENTS.md](../AGENTS.md) · [API.md](API.md) · [RUNBOOK.md](RUNBOOK.md)

## 1. 上线前 48 小时 Check-List

### 1.1 代码质量

- [ ] `ruff check .` 无 error
- [ ] `ruff format --check .` 无 diff
- [ ] `pytest -m "not live and not network and not e2e and not slow"` 全过
- [ ] `powershell -NoProfile -ExecutionPolicy Bypass -File scripts\smoke.ps1` 全过（Windows，默认临时端口 8767）
- [ ] `bash scripts/smoke.sh` 全过（Git Bash / Linux / macOS，默认临时端口 8767，含 Round 2 四场景）
- [ ] `python -m build --wheel` 成功
- [ ] CI 全绿（GitHub Actions）

### 1.2 配置

- [ ] `.env` 已生成：`cp .env.example .env`
- [ ] **必设**：至少一个 LLM API key（DEEPSEEK_API_KEY / DASHSCOPE_API_KEY / OPENAI_API_KEY / ANTHROPIC_API_KEY 之一）
- [ ] 可选：`ATA_LLM_PROVIDER` / `ATA_LLM_MODEL`
- [ ] **生产环境**：必须把 web 放在反向代理 (nginx / Caddy / cloud LB) 后面做 TLS + 鉴权 (v7 已删除 ATA_WEB_AUTH_TOKEN)
- [ ] 缓存目录可写：`ATA_DATA_CACHE_DIR` / `ATA_RESULTS_DIR`
- [ ] 端口未占用：`8766`（默认）
- [ ] 如本机已有 dev console 占用 `8766`，smoke 脚本无需停止它；脚本默认使用 `8767`，也可用 `ATA_WEB_PORT` 覆盖

### 1.3 数据

- [ ] 跑过至少一次 build_cache：`python -m advanced_trading_agent.data_agent.build_cache --date <today>`
- [ ] 检查 `~/.advanced_trading_agent/results/local_cache/` 有数据
- [ ] 至少 `board_index.json` + `daily/*.parquet` 存在

> **冷缓存行为（审计 P1-2，2026-08-10）**：未缓存交易日首次提问时，后端不再同步阻塞
> SSE——检测到冷缓存后后台 daemon 构建，前端收到 `data_not_ready` 事件（卡片
> “数据正在后台准备”），轮询 `GET /api/v1/roundtable/data-status` 就绪后自动续流。
> 首次冷启动（约 1-3 分钟）期间用户看到等待卡而非冻结画面；建议上线前仍按上方
> checklist 预构建常用交易日缓存，避免首日每个提问都走后台构建。

### 1.4 文档

- [ ] [README.md](../README.md) 与代码同步
- [ ] [AGENTS.md](../AGENTS.md) § 1 必读列表完整
- [ ] [API.md](API.md) 与实际端点一致
- [ ] [CHANGELOG.md](../CHANGELOG.md) 已写本次版本
- [ ] `disclaimer` 徽章可见（"研究辅助 · 系统不下单 · 不构成交易建议"）

### 1.5 安全

- [ ] v7 起无内置 token; 生产环境必须用反向代理做 TLS + 鉴权 (Basic Auth / OIDC / mTLS)
- [ ] 启动日志**没有** 鉴权相关 ERROR（v7 已删除，保留此处作为反代部署检查点）
- [ ] CSP header 注入正确（`/healthz` 检查响应头）
- [ ] `gitleaks` 扫描无 key 泄露

### 1.6 可观测

- [ ] `/healthz` 返回 200 `{ok: true}`
- [ ] `/readyz` 返回 200 且 `checks.{memory, cache, llm}` 都是 `ok`
- [ ] `/api/v1/system/metrics` 返回 prometheus 格式（v1 启用后）
- [ ] 启动日志带 `request_id` 格式（v1 启用后）

### 1.7 Round 2 W1-W3 排期

| 周期 | 交付 | 验收 |
|------|------|------|
| W1 | P0 NEUTRAL schema + S1 industry_quality | mapping 缺失触发 NEUTRAL，fixture/单测全过 |
| W2 | S2 etf_microstructure + S3 H/P/U/R 投票与 6 pattern | ETF 执行性不足触发 NEUTRAL，四席一致/矛盾场景可复现 |
| W3 | S4 pre_roundtable_evidence + S5 smoke/文档/归因隔离 | 四场景 smoke 通过，NEUTRAL 不进 signal_attribution |

## 2. 上线步骤

> **2026-07-31 决定**：CLI (`advanced_trading_agent.main`) + REPL (`interactive_cli.py`) 已全砍。
> 唯一对外入口是 **Web console**。详见 § 12 决策记录 + `docs/research/launch-readiness-2026-07-31.md`。

### 2.1 单机直接跑（demo / 内部用）

```bash
# 1. 装
git clone <repo> && cd advanced_trading_agent
python -m venv .venv && .venv\Scripts\activate     # Windows
pip install -e ".[dev,data,autogen]"

# 2. 配
cp .env.example .env
# 编辑 .env，至少填一个 LLM api_key (v7 删除了 ATA_WEB_AUTH_TOKEN)

# 3. 拉数据（一次性脚本，非 CLI 子命令）
python -m advanced_trading_agent.data_agent.build_cache --date $(date +%F)

# 4. 起 Web console（唯一对外入口）
python -m advanced_trading_agent.web.console --host 0.0.0.0 --port 8766

# 5. 验证
curl http://127.0.0.1:8766/healthz
curl http://127.0.0.1:8766/api/v1/system/status
```

### 2.2 Docker 部署（推荐）

> Dockerfile 在 Phase 1 落地后可用

```bash
# 1. 构建
docker build -t qiandun/console:1.0.0 .

# 2. 运行
docker run -d \
  --name qiandun-console \
  -p 8766:8766 \
  -e DASHSCOPE_API_KEY="$DASHSCOPE_API_KEY" \
  -v /data/ata-cache:/app/data/cache \
  -v /data/ata-results:/app/data/results \
  qiandun/console:1.0.0

# 3. 验证
curl http://127.0.0.1:8766/api/health
```

### 2.3 Docker Compose

```yaml
# docker-compose.yml
version: '3.8'
services:
  console:
    image: qiandun/console:1.0.0
    ports:
      - "8766:8766"
    environment:
      - DASHSCOPE_API_KEY=${DASHSCOPE_API_KEY}
      - ATA_DATA_CACHE_DIR=/app/data/cache
      - ATA_RESULTS_DIR=/app/data/results
    volumes:
      - ./data/cache:/app/data/cache
      - ./data/results:/app/data/results
    restart: unless-stopped
    healthcheck:
      test: ["CMD", "curl", "-f", "http://127.0.0.1:8766/api/health"]
      interval: 30s
      timeout: 5s
      retries: 3
```

## 3. 灰度策略

### 3.1 阶段

| 阶段 | 比例 | 周期 | 退出条件 |
|------|------|------|----------|
| 内测 | 1 个开发账号 | 1 天 | 无 P0 bug |
| 小流量 | 5% | 3 天 | P95 延迟 < 30s，无 P1 bug |
| 半量 | 50% | 3 天 | 错误率 < 1% |
| 全量 | 100% | — | 连续 7 天稳定 |

### 3.2 灰度开关

```bash
# 通过环境变量控制
ATA_CANARY_PERCENT=5   # 仅 5% 用户进入新版本
```

（v1 落地）

## 4. 回滚

### 4.1 触发条件

- P0 bug 在生产环境出现
- 错误率 > 5%
- P95 延迟 > 60s
- 数据源全部失败且无可用回退

### 4.2 回滚步骤

```bash
# Docker 方式
docker stop qiundun-console
docker run -d --name qiandun-console \
  qiandun/console:1.0.0-previous   # 上一个稳定版

# Git 方式
git checkout v1.0.0-previous
pip install -e ".[dev,data,autogen]"
python -m advanced_trading_agent.web.console --host 0.0.0.0 --port 8766
```

### 4.3 回滚后

1. 在 CHANGELOG 标记 `REVERTED`
2. 写 post-mortem（`docs/INCIDENTS/YYYY-MM-DD-xxx.md`）
3. 更新 [RUNBOOK.md](RUNBOOK.md) 补充应对方案

## 5. 监控指标（v1 启用后）

### 5.1 必看

| 指标 | 来源 | 阈值 |
|------|------|------|
| HTTP QPS | prometheus | — |
| P95 延迟 | prometheus | < 30s |
| 错误率 | prometheus | < 1% |
| 限流命中 | prometheus | < 5% |
| LLM 调用成功率 | prometheus | > 95% |
| 硬风控 veto 率 | prometheus | < 20% |
| 缓存命中率 | prometheus | > 80% |
| NEUTRAL 决策占比 | prometheus / audit | < 10% |
| memory_agent.attribution_skip_count | prometheus / audit | 与 NEUTRAL 决策数一致 |

### 5.2 业务

| 指标 | 含义 |
|------|------|
| 每日盘后运行次数 | 用户活跃度 |
| 平均 LLM token/次 | 成本 |
| 圆桌平均时长 | 体验 |
| 风控 veto 原因分布 | 策略校准 |
| neutral_sources 分布 | 定位 industry_quality / etf_microstructure 数据缺口 |
| data_dimensions_degraded TopN | 数据源补齐优先级 |

## 6. 应急

- 详见 [RUNBOOK.md](RUNBOOK.md)
- 24h 升级路径：见 `AGENTS.md` § 10

---

**最后更新**：2026-08-01
**配套**：[AGENTS.md](../AGENTS.md) · [API.md](API.md) · [RUNBOOK.md](RUNBOOK.md)
