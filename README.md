# JD Cart Price Monitor

一个本地优先、低 Token 消耗的京东购物车价格监控项目。

项目每天在已登录的 Chrome 中打开京东购物车，由京东网页自行完成登录鉴权和动态签名；本地 Chrome 扩展只截取购物车接口返回的数据，Python 负责保存快照和计算价格变化，最后才把精简结果交给 Codex 生成购买建议。

> 当前版本已在 macOS、Google Chrome 和真实京东购物车上完成端到端验证。

## 项目目标

- 不逆向或伪造京东的动态签名。
- 不把京东 Cookie 交给 AI，也不要求每天复制 Cookie。
- 抓取、解析、存储和价格计算全部由确定性代码完成。
- AI 只读取每件商品的决策字段，不读取原始响应、页面 HTML 或完整历史。
- 不修改购物车、不提交订单、不自动购买。
- 每次定时执行都有明确的启动、健康检查、超时和进程清理边界。

## 系统架构

```mermaid
flowchart LR
    A["Codex 自动任务 / 手动命令"] --> K["文件桥接\n请求 ID / 紧凑结果"]
    K --> C["按需 LaunchAgent\n在沙箱外执行完整流程"]
    C --> B["run_cart_daily.py\n执行编排与监护"]
    B --> J["本地 HTTP 服务\n127.0.0.1:8787"]
    B --> D["Google Chrome\n京东购物车页面"]
    D --> E["京东购物车接口\n网页自行签名"]
    E --> F["Chrome 采集扩展\n截取并精简响应"]
    F --> J
    J --> G["SQLite\n快照与价格历史"]
    G --> B
    B --> H["紧凑 JSON\n每件商品的价格决策字段"]
    H --> I["Codex\n逐件购买建议"]
```

## 单次执行时序

1. Codex 侧脚本写入仅含请求 ID 和超时参数的请求文件，唤醒休眠的 LaunchAgent。
2. LaunchAgent 在 Codex 应用沙箱外运行完整的确定性执行器；Codex 不直接访问京东或本地 HTTP 端口。
3. 执行器检查项目目录，然后请求 `GET /api/health` 和 `GET /api/cart/dashboard`；服务不存在时启动 `run.py` 子进程。
4. 记录执行前的 `run_id` 和最近一次运行记录 ID，防止把旧数据误判为本次结果。
5. 打开 `https://cart.jd.com/cart_index`。
6. 京东页面使用现有 Chrome 登录状态，生成动态签名并请求购物车接口。
7. 扩展同时监听 `fetch` 和 `XMLHttpRequest`，捕获 `pcCart_jc_getCurrentCart` 响应。
8. 扩展立即丢弃原始响应，在同一商品子树内关联 SKU、名称、嵌套的 `PriceShow` 展示价和数量，不读取 Cookie；字段名大小写敏感，且不回退到 `price`、`jdPrice` 或 `Price`。
9. 扩展使用“本次页面加载随机标识 + 精简内容”计算 SHA-256 快照 ID，并最多重试三次：同一次提交重试保持幂等，下次定时打开页面时即使价格未变也会生成新快照。
10. 扩展同时向 `/api/cart/status` 上报版本、阶段和字段计数；不包含原始响应、字段值、Cookie 或商品明细。执行失败时可精确区分接口未命中、响应解析失败、缺少 `PriceShow`、关联失败和提交失败。
11. 服务校验请求和字段，在一个 SQLite 事务中保存商品与价格历史。
12. 执行器每秒检查一次 dashboard。只有 `run_id` 变化才判定整条链路成功。
13. 脚本只输出总数，以及每件商品的当前价、历史最低价、严格 7 日涨跌和样本数；原始响应不会进入模型上下文或数据库。
14. 如果本地服务由本次执行器启动，成功、失败或异常退出时都会在 `finally` 中关闭。
15. 执行器以原子替换方式写入紧凑结果文件并退出；LaunchAgent 回到休眠状态，Codex 读取结果后才进行购买建议分析。

## 服务生命周期

默认使用一次性服务模式。Codex 定时任务在 macOS 应先安装一次按需执行器：

```bash
python3 scripts/install_macos_worker.py
```

该 LaunchAgent 不是常驻服务，不包含 Cookie，也不会调用 AI。它负责在沙箱外执行确定性的浏览器采集流程，解决定时任务不能监听或访问本地端口的问题。完整生命周期是：

```text
写入请求 → 唤醒执行器 → 启动服务 → 接收快照 → 写入紧凑结果 → 关闭服务和执行器
```

执行器只关闭自己启动的服务子进程。如果运行前已经有手动启动的 dashboard 服务，它会复用该服务并在结果中标记 `cleanup: not_owned`，不会误杀用户管理的进程。

如需一直查看 Web dashboard，可以手动运行：

```bash
python3 run.py
```

这时服务由用户管理，需要通过 `Ctrl+C` 关闭。

## 监护与失败边界

| 阶段 | 成功信号 | 超时/失败行为 |
|---|---|---|
| 项目校验 | 必需脚本与扩展文件存在 | 返回 `invalid_project` |
| 服务探测 | health 和 dashboard 返回有效 JSON | 区分端口冲突与服务异常 |
| 服务启动 | 默认 8 秒内通过健康检查 | 返回 `server_start_failed` 并清理子进程 |
| Chrome 启动 | 系统命令返回 0 | 返回 `chrome_open_failed` |
| 快照等待 | 默认 60 秒内出现新 `run_id` | 返回 `snapshot_timeout` |
| 服务存活 | 轮询 dashboard 正常 | 连续三次不可用返回 `server_lost` |
| 数据保存 | `cart_sync_runs.status=success` | 回滚不完整快照，并单独保存失败记录 |
| 扩展传输 | 本地接口返回 `ok: true` | 同一次页面加载使用同一快照 ID 最多重试三次；下一次页面加载生成新 ID |
| AI 分析 | 收到脚本最终紧凑 JSON | 不重新抓取、不重新计算、不自动重试 |

## 环境要求

- macOS（当前自动打开 Chrome 和 LaunchAgent 安装脚本针对 macOS）
- Python 3.10+
- Google Chrome
- 已登录京东的 Chrome 用户配置
- 可选：Codex 桌面应用，用于 Skill 和每日 AI 简报

项目运行不依赖第三方 Python 包。

## 快速开始

### 1. 获取项目

```bash
git clone https://github.com/SikW-04-27/jd-price-monitor.git
cd jd-price-monitor
```

如果尚未发布到 GitHub，可以直接使用当前项目目录。

### 2. 可选配置

推荐的 Chrome 扩展模式不需要 Cookie 或外部 AI Key。只需要在希望修改数据库路径或端口时创建 `.env`：

```bash
cp .env.example .env
chmod 600 .env
```

`.env` 已被 `.gitignore` 排除，禁止提交真实 Cookie、API Key 或其他登录凭证。

### 3. 安装 Chrome 采集扩展

1. 在 Chrome 打开 `chrome://extensions`。
2. 开启“开发者模式”。
3. 点击“加载已解压的扩展程序”。
4. 选择仓库中的 `chrome-extension` 目录。
5. 确认扩展“京东购物车价格采集器”保持启用。
6. 在同一个 Chrome 用户配置中登录京东。

扩展权限范围：

- 只注入 `https://cart.jd.com/*`。
- 只向 `http://127.0.0.1:8787/*` 发送整理后的购物车字段。
- 不读取浏览器 Cookie API。
- 不修改购物车、不点击结算、不提交订单。

### 4. 运行一次真实采集

macOS 上先安装一次按需执行器（Codex 每日自动任务必需）：

```bash
python3 scripts/install_macos_worker.py
```

安装只注册一个休眠的 LaunchAgent。卸载命令：

```bash
python3 scripts/install_macos_worker.py --uninstall
```

```bash
python3 skills/jd-cart-daily/scripts/run_daily.py --project "$PWD"
```

成功输出示例：

```json
{
  "ok": true,
  "run_id": 27,
  "summary": {
    "total": 10,
    "drops": 1,
    "rises": 0,
    "unchanged": 9,
    "cart_total_cents": 281440
  },
  "items": [
    {
      "sku": "100012345678",
      "name": "示例商品",
      "current_price_cents": 9900,
      "historical_low_cents": 9500,
      "week_ago_price_cents": 10900,
      "week_change_percent": -9.17,
      "above_historical_low_percent": 4.21,
      "at_historical_low": false,
      "sample_count": 9
    }
  ],
  "monitor": {
    "server": "started",
    "chrome": "opened",
    "snapshot": "received",
    "cleanup": "terminated"
  }
}
```

第一次采集用于建立基准。从第二次开始可以比较上次价格；至少积累到 7 天前的样本后，才会输出严格 7 日涨跌。

## Codex Skill

仓库内的 canonical Skill 源码位于：

```text
skills/jd-cart-daily/
```

安装或更新到当前用户的 Codex：

```bash
python3 scripts/install_skill.py
```

`~/.codex/skills/jd-cart-daily` 是安装副本，不是源码。修改应提交到仓库中的 `skills/jd-cart-daily`，然后重新运行安装脚本同步。

可以在 Codex 中这样调用：

```text
使用 $jd-cart-daily 检查今天的京东购物车价格。
```

创建每日自动任务时，可以让 Codex 每天上午 9 点调用 `$jd-cart-daily`。Skill 会先运行确定性脚本，AI 只解释脚本的最终 JSON。

## macOS 确定性定时任务

如果只需要每天保存快照和输出 JSON，不需要 Codex 分析，可以安装 LaunchAgent：

```bash
python3 scripts/install_macos_schedule.py --hour 9 --minute 0
```

日志位于：

```text
.run/daily.log
.run/daily-error.log
```

LaunchAgent 不会调用 AI。需要购买建议时，使用 Codex Skill 和 Codex 自动任务。

## Web Dashboard

手动启动：

```bash
python3 run.py
```

浏览器访问 <http://127.0.0.1:8787>，可以查看：

- 当前购物车商品
- 上次价格与当前价格
- 涨跌金额和百分比
- 历史最低价
- 采集样本数
- 最近一次持久化的独立 AI 分析

## 数据与价格计算

默认数据库：

```text
data/monitor.db
```

主要数据表：

- `cart_sync_runs`：每次采集的状态、时间、错误和幂等快照 ID。
- `cart_items`：当前购物车商品及 active 状态。
- `cart_price_history`：每次成功采集的价格和数量。
- `daily_analyses`：独立 AI 模式保存的历史分析。

计算规则：

- `change_cents = 当前价格 - 上次价格`
- 历史最低价取该 SKU 所有成功快照的最小值。
- 严格 7 日基准取“当前快照之前至少 7 天、距离 7 天最近”的一条价格；没有该样本时输出 `null/样本不足`，不使用更短周期替代。
- `week_change_percent = (当前价格 - 7日基准价格) ÷ 7日基准价格 × 100%`
- 购物车总价按 `价格 × 数量` 汇总。
- 本次未出现的旧 SKU 会标记为 inactive，不删除历史。
- 数据库写入使用事务，失败时不会留下半份快照。

数据库和运行产物已被 `.gitignore` 排除。

## 本地 API

| 方法 | 路径 | 用途 |
|---|---|---|
| `GET` | `/api/health` | 服务身份和健康检查 |
| `GET` | `/api/cart/dashboard` | 最新快照、统计和历史对比 |
| `POST` | `/api/cart/import` | Chrome 扩展提交精简快照 |
| `GET/POST` | `/api/cart/status` | 读取/上报仅含阶段与计数的临时采集诊断 |
| `POST` | `/api/cart/sync` | 旧版 Cookie 模式直接同步 |

服务默认只监听 `127.0.0.1`，不会向局域网或公网开放。

## Token 使用策略

以下步骤不使用 AI Token：

- 打开 Chrome
- 捕获接口响应
- JSON 字段提取
- SQLite 写入
- 历史最低价计算
- 上次价格比较
- 严格 7 日涨跌计算
- 涨跌汇总

交给 Codex 的内容只包括：

- 商品总数和涨跌数量
- 购物车总价变化
- 每件当前商品的 SKU、精简名称、当前价、历史最低价、7 日基准、7 日涨跌和样本数

AI 输出一行概览和一张表格：`商品 | 当前价 | 历史最低 | 近7日涨跌 | AI建议`。每件当前商品只出现一次；没有 7 日基准时明确写“样本不足”，并且不能仅凭同一天的多次采集建议购买。

## 独立命令

```bash
# 受监护的推荐采集流程
python3 scripts/run_cart_daily.py --project "$PWD"

# 完整本地报表
python3 scripts/report.py

# AI 所需的紧凑 JSON
python3 scripts/report.py --compact

# 使用 fixture 测试解析器，不访问京东
python3 scripts/sync_cart.py --fixture tests/fixtures/cart.html --db /tmp/cart-test.db

# 检查 Skill 安装目标但不写入
python3 scripts/install_skill.py --dry-run
```

`scripts/daily.py`、`scripts/sync_cart.py` 和诊断脚本中的直接 Cookie 模式用于兼容与排错，不是推荐的日常采集方式。京东新版接口包含动态签名，优先使用 Chrome 扩展。

## 测试

```bash
python3 -m unittest discover -s tests -v
node --check chrome-extension/capture.js
node --check chrome-extension/relay.js
node tests/test_normalizer.js
```

Skill 校验：

```bash
python3 /path/to/skill-creator/scripts/quick_validate.py skills/jd-cart-daily
```

## 项目结构

```text
jd-price-monitor/
├── chrome-extension/          # 捕获京东购物车接口响应
├── jd_monitor/               # HTTP 服务、数据库与价格计算
├── scripts/
│   ├── run_cart_daily.py     # 推荐的一次性编排与监护入口
│   ├── run_cart_worker.py    # 沙箱外执行并原子写入结果
│   ├── run_via_launch_agent.py # Codex 沙箱内的文件桥接入口
│   ├── macos_worker.py       # 按需 LaunchAgent 生命周期控制
│   ├── install_macos_worker.py
│   ├── install_skill.py      # 安装仓库内 Codex Skill
│   └── install_macos_schedule.py
├── skills/jd-cart-daily/     # 可提交到 GitHub 的 Skill 源码
├── static/                   # 本地 Dashboard
├── tests/                    # 单元测试和 fixture
├── .env.example
├── .gitignore
├── README.md
└── run.py
```

所有需要公开和维护的代码都位于本仓库中。Chrome 中加载的扩展和 `~/.codex/skills` 中的 Skill 是本地安装产物。

## 隐私与安全

- 不要提交 `.env`、数据库、日志或浏览器数据。
- `JD_COOKIE` 等同于京东登录凭证；推荐模式不需要配置它。
- 如果 Cookie 曾经出现在聊天记录、Issue、日志或 Git 历史中，应立即退出京东并重新登录，使旧 Cookie 失效。
- 本地导入接口限制请求体大小和商品数量，并校验采集器请求头。
- CORS 只响应京东购物车页面或 Chrome 扩展来源。
- 本项目不提供自动下单功能。

## GitHub 公开发布检查

首次发布前建议执行：

```bash
git init
git add .gitignore .env.example README.md chrome-extension jd_monitor scripts skills static tests run.py
git status
```

提交前必须确认：

1. `git status` 中没有 `.env`、`data/monitor.db`、`.run/` 或 `.DS_Store`。
2. 搜索不到真实 Cookie、API Key、用户名或个人绝对路径。
3. README 中的仓库地址与实际 GitHub 仓库一致。
4. 已选择合适的开源许可证。

本项目当前没有附带开源许可证。GitHub 仓库公开只代表代码可见，不自动授予他人复制、修改或分发权。发布前请根据期望选择 MIT、Apache-2.0 或其他许可证。

## 已知限制

- 当前自动打开 Chrome 和 LaunchAgent 安装流程主要面向 macOS。
- 电脑休眠、Chrome 未登录京东或扩展被禁用时，当次任务会失败。
- 单次快照以页面首次命中的购物车接口响应为准；京东分页或懒加载的后续商品可能不会包含。因此当前版本更适合监控近期加入、首批加载的商品，而不是保证覆盖整个购物车。
- 京东可能修改接口名或 JSON 字段，届时需要更新扩展适配器。
- 采集价格严格使用购物车接口商品对象的 `PriceShow` 字段，不回退到其他价格字段；它不保证包含会员价、优惠券、结算页优惠或最终支付价。
- 自动任务不会预测未来价格，也不会推测库存和促销规则。
- Codex 自动任务生成的文字结果保存在 Codex 任务中；只有独立 AI 脚本的结果会写入 `daily_analyses`。

## 免责声明

本项目仅用于个人购物车价格记录与技术学习。请遵守京东服务条款、当地法律法规，并控制访问频率。项目与京东无隶属或合作关系。
