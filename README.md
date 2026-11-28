# 微听巡演·助听接收器返修溯源

基础设施 / 数据库 · 关系图闭包与多路径增量维护 · 小型纯后端服务

微听巡演器材中心有 14 名维护员，为剧场提供随身感应助听接收器。返修时技师可将同一故障板关联到不同的检测路径，追溯员再按整机编号找失灵零件。手工作业靠白板和换板表，常遇到同一个零件有多条证据、撤回一条记录导致事故丢失上游关联、设备套件互相引用形成闭环。输入是从维修台抄录的部件清册及连线修订，输出是交给巡演装车人员的受影响整机清单和路径计数。

## 模块

1. 接收器部件清册
2. 故障连线修订
3. 多路径闭包维护
4. 影响范围核查
5. 双端离线修订合并（边级三方合并 · 成环整退 · 幂等回执 · 版本链 CAS）

## 双端离线合并

两组技师拿同一份返修底稿（共同祖先 `base`）离线各自改连线，交班时合并成一份可直接核查的新底稿。
入口为 `POST /api/merges`，操作员或管理员可用。

- **各自无环**：每端的 add/remove 操作序先独立应用并做无环校验，单侧成环或操作非法（未知节点、自环、重复加、拆空线）直接 `400`，不落任何记录。
- **边级三方合并**：按边对基线与两端终态分类。两端一致拆线则采纳；只有一端新增则采纳；
  一端拆线而另一端保留/接回、或两端各自新增同一条线，记为边冲突，回执报出具体 `parent/child` 与原因
  （`remove_vs_readd`、`remove_vs_keep`、`keep_vs_remove`、`added_by_both`）。
- **合起来成环整份退回**：边冲突清空后再对合并图做环检测，成环则整单 `409` 退回并随回执报出环上的边，
  不产生新底稿，现用底稿照常可查。
- **版本链与并发保护**：`input_batches` 以 `root_id` 串成版本链，每次成功合并写入 `version+1` 的新底稿。
  请求须携带 `base_version`；事务内锁定版本链头部（PostgreSQL `FOR UPDATE`），若期间已有新版生效
  （头部版本不符），本次合并以 `version_conflict` 退回，已生效改动不会被覆盖。
- **幂等重试**：请求带 `idempotency_key`。同一键的重试不新增底稿，回放原回执（成功或失败均回放），
  回执 `replayed=true`，响应头 `Idempotent-Replay: true`。失败回执在独立事务持久化，因此冲突重试仍给原回执。
- 辅助接口：`GET /api/merges/{key}` 取回执；`GET /api/batches/{id}/lineage` 看同一版本链的全部底稿版本。

```json
{
  "base_id": "<底稿 ID>",
  "base_version": 0,
  "idempotency_key": "shift-2026-11-28-merge-01",
  "side_a": [{"action": "remove", "parent": "MOD-DSP", "child": "PCB-42"}],
  "side_b": [
    {"action": "remove", "parent": "MOD-DSP", "child": "PCB-42"},
    {"action": "add", "parent": "MOD-DSP", "child": "PCB-42"}
  ]
}
```
上例中 A 端拆线、B 端拆后接回，回执 `409` 且 `reason=remove_vs_readd`，指明冲突线 `MOD-DSP -> PCB-42`。

## 本地测试

无容器环境下后端回退到进程内 SQLite（`StaticPool` 共享连接），纯领域逻辑不依赖数据库：

```bash
cd backend && python3 -m pytest tests/ -q
```

## 核心机制

PostgreSQL 事务存边和闭包计数。新增或撤回一条边时取其祖先与后代的笛卡尔积，用前后路径数的乘积增减贡献；由 Python 拓扑动态规划独立复算全部路径。

每张返修单独立处理一份有向无环图，路径按不同边序列计数，零长度自身路径只用于增量计算。事务内的会话临时表在结束后清除，申请记录保留每步判定和最终核查回执。

## 启动

```bash
cp .env.example .env
docker compose up --build -d --wait
docker compose exec -T backend python -m scripts.seed_demo
```

API 网关 `http://127.0.0.1:18477`。直接后端端口为 `19477`，数据库端口为 `17977`。
查看 `/health`、`/api/profile` 和 `/openapi.json`。各端口默认仅监听本地回环地址。

| 服务 | 职责 |
|---|---|
| gateway | NGINX API 反向代理 |
| backend | Python 3.11、FastAPI、Pydantic、SQLAlchemy |
| worker | SQL 持久队列、业务执行和运行证据 |
| db | PostgreSQL 16 / 输入、任务、证据和审计 |
| redis | Worker 心跳与依赖健康 |

## 演示权限

三个账户共用本地演示密码 `Xuzhe-lab-2026`。关闭 `SEED_DEMO` 后启动时跳过演示种子。
如需接入其他客户端，使用实际配置覆盖示例签名密钥及数据库口令。

| 账户 | 能力 |
|---|---|
| `viewer@demo.local` | 读取输入、任务和下载已完成证据 |
| `operator@demo.local` | 读取并提交输入和执行任务 |
| `admin@demo.local` | 以上权限及读取审计记录 |

## 业务交班剧本

1. 访问 `http://127.0.0.1:18477/health`，确认数据库与 worker 就绪。
2. POST `/api/auth/login` 取得操作员 JWT。随后的鉴权请求使用 `Authorization: Bearer <access_token>`。
3. GET `/api/batches` 获取交班样本 ID，再 GET `/api/batches/{id}` 读取输入和校验和。
4. POST `/api/batches` 保存这次交班快照，请求示例如下。
5. POST `/api/runs` 携带 `{"input_id":"<新批次 ID>"}` 创建后台执行。
6. GET `/api/runs/{id}` 直到状态为 `succeeded`，检查证据。
7. GET `/api/runs/{id}/export` 下载 JSON。管理员可以从 `/api/audit` 查到创建、排队和完成记录。

```json
{
  "label": "交班验证",
  "data": {
    "repair_ticket": "WT-4827",
    "components": [
      {
        "code": "RX-70",
        "label": "黑匣子剧场 70 号接收器",
        "category": "receiver"
      },
      {
        "code": "RX-71",
        "label": "黑匣子剧场 71 号接收器",
        "category": "receiver"
      },
      {
        "code": "MOD-DSP",
        "label": "解码测量模块",
        "category": "module"
      },
      {
        "code": "MOD-LOOP",
        "label": "感应换板模块",
        "category": "module"
      },
      {
        "code": "PCB-42",
        "label": "湿损接收电路板",
        "category": "part"
      },
      {
        "code": "ANT-09",
        "label": "机壳线圈",
        "category": "part"
      }
    ],
    "baseline": [
      {
        "parent": "RX-70",
        "child": "MOD-DSP"
      },
      {
        "parent": "RX-70",
        "child": "MOD-LOOP"
      },
      {
        "parent": "RX-71",
        "child": "MOD-LOOP"
      },
      {
        "parent": "MOD-DSP",
        "child": "PCB-42"
      },
      {
        "parent": "MOD-LOOP",
        "child": "ANT-09"
      }
    ],
    "adjustments": [
      {
        "action": "add",
        "parent": "MOD-LOOP",
        "child": "PCB-42"
      },
      {
        "action": "remove",
        "parent": "MOD-DSP",
        "child": "PCB-42"
      },
      {
        "action": "add",
        "parent": "PCB-42",
        "child": "RX-70"
      },
      {
        "action": "remove",
        "parent": "MOD-DSP",
        "child": "PCB-42"
      }
    ],
    "suspect": "PCB-42"
  }
}
```

## 目录与配置

- `backend/src/domain/` 包含业务规格、输入、样本和机制实现。
- `backend/src/routes/`、`services/`、`repositories/` 对应接口、执行和存取。
- `backend/src/models.py` 定义用户、批次、任务、运行证据与审计表。
- `backend/src/constants.py` 和 OpenAPI 定义角色与运行状态。任务状态依次为 queued、running、succeeded 或 failed。
- `.env.example` 包含回环端口、数据库驱动、Redis 地址、JWT 与 seed 配置。
- 开发时可以用 `docker compose up -d --build backend worker` 单独迭代 Python 服务。BI 或其他下游可读取导出的 JSON。
- 停止并清除本次演示数据使用 `docker compose down -v --remove-orphans`。

## 许可证

本批项目使用 MIT License，见 LICENSE。
