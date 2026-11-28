# 微听巡演·助听接收器返修溯源

基础设施 / 数据库 · 关系图闭包与多路径增量维护 · 小型纯后端服务

微听巡演器材中心有 14 名维护员，为剧场提供随身感应助听接收器。返修时技师可将同一故障板关联到不同的检测路径，追溯员再按整机编号找失灵零件。手工作业靠白板和换板表，常遇到同一个零件有多条证据、撤回一条记录导致事故丢失上游关联、设备套件互相引用形成闭环。输入是从维修台抄录的部件清册及连线修订，输出是交给巡演装车人员的受影响整机清单和路径计数。

## 模块

1. 接收器部件清册
2. 故障连线修订
3. 多路径闭包维护
4. 影响范围核查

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
