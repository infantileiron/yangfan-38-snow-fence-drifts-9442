# 垣岭风雪·导雪栅堆雪走廊补测

用沿栅与下风向的两维坐标估计堆雪深度，把区间跨线和空白样带交给测深队。

垣岭风雪观测站导雪栅试验组 · 5 人，以独立样线记录一场风雪后的堆雪形状。测深员沿导雪栅设置样线，逐桩登记下风向距离和雪深。站员在等距纸上画雪峰，用相邻读数猜未测区，再电话交代待补测点。

- 堆雪边界沿栅和下风向变化速率不同，等距最近点常把狭窄的峰区涂宽。
- 离测点较远的区域也会得到一个估计深度，缺少不确定性时容易被当成已实测。
- 补测点按紧急程度选取，同一条样线交给测深员时又需要按行进顺序排站。

**上游** 输入同轮风雪后的测点相对于导雪栅的桩号坐标。整条样线划为拟合、盲测或待补测。候选点只记录坐标。

**下游** 给试验员输出深雪走廊与需要补测的点，给下班测深员输出按样线分组并按距离排序的已签路线。

## 业务接口

| 模块 | 接口 |
|---|---|
| 导雪栅样线批 | `GET /api/datasets` 查询，`POST /api/datasets` 按内容哈希登记 CSV（改名、调序归并同批） |
| 拟合方案比选 | `GET /api/schemes` 方案注册表，`POST /api/datasets/{id}/fit-comparison` 仅用拟合样线留线比较，`POST /api/datasets/{id}/schemes` 选定方案 |
| 盲测批次台账 | `GET /api/datasets/{id}/blind` 查询批次盲测状态机 |
| 雪深曲面重建 | `POST /api/runs` 提交异步计算（可带 `scheme`），`GET /api/runs/{id}` 读取状态、结果、指标与门槛裁决 |
| 中断恢复 | `POST /api/runs/{id}/resume`（别名 `/retry`）只续评原计算单、原方案 |
| 补测坐标预测 | `GET /api/domain/snow-transect-packets/{run_id}` 提供下游结构化数据（仅盲测过线后发布），`GET /api/runs/{id}/csv` 导出明细（未过线时为盲测逐点明细） |
| 样线补测包 | `POST /api/runs/{id}/review` 复核签发，`GET /api/runs/{id}/handoff.csv` 导出已签发项目 |
| 审计 | `GET /api/audit` 读取导入、方案选定、计算、盲测开读/裁决/释放/恢复、签发、退回记录 |

## 模型与输入

**各向异性 Matérn 高斯过程与预测区间补测分流**

Matérn 3/2 核以沿栅 19 m、下风 11 m 缩放距离，模型标准化后加入 0.008 噪声方差。先以三条以上拟合样线拟合，在独立盲测样线上要求 MAE 至少比中位数基线低 10%，且 95% 区间覆盖达到 50%。通过后用同轮全体实测点重建雪深场。按 μ ± 1.96σ 生成预测区间并截断非负。先核验下界达到阈值的深雪点，再把宽度至少 44 cm 的点视为待补空白，剩余区间穿越阈值的点用于确认边界。

| CSV 字段 | 含义 | 格式 |
|---|---|---|
| `sample_id` | 测点编号 | text |
| `survey_round` | 观测轮次 | text |
| `transect` | 样线编号 | text |
| `along_fence_m` | 沿栅桩距（m） | 0–300 |
| `downwind_m` | 下风向距离（m） | 0–150 |
| `split` | 测点用途 | 实测拟合 / 实测盲测 / 待补测 |
| `depth_cm` | 实测雪深（cm） | 0–600 · 可空 |

运行参数 `drift_threshold_cm` 默认 57，范围 20–130。比较模型区间下界、宽度和阈值覆盖，生成实地补测建议。

数据不足或输入口径不成立时，任务返回 `failed` 及诊断信息。演示使用固定种子；可用数据版本 SHA-256、运行参数与依赖版本复现。

## 盲测批次治理：方案比选与一次盲测

怕在同一批观测上反复换方案、挑到「碰巧过线」的盲测成绩，系统把盲测设计成每批观测只有一次的受控机会，台账 `blind_batches` 贯穿受理、开读、裁决与恢复：

1. **批次身份只看内容**：登记时按行内容规范排序后计算 SHA-256（`utils.csv_data.digest`）。改文件名、调换行序的同一批 CSV 会归并到同一数据版本（响应 `created=false`、`id/checksum` 不变），因此不会借改名或调序获得第二次盲测。
2. **先用拟合样线选定方案**：`GET /api/schemes` 返回注册表中的拟合方案（默认 `mat32-aniso-19-11` 即上文档案规定的各向异性 Matérn 3/2，另有等向 Matérn、Matérn 5/2、RBF、宽尺度对照）。`POST /api/datasets/{id}/fit-comparison` 仅用「实测拟合」样线做留整条样线交叉验证（LOOTO MAE），给出各方案分数与排序，**全程不读取盲测读数**；`POST /api/datasets/{id}/schemes` 由分析员把选定方案写入批次台账。
3. **再交盲测，方案与计算单绑定**：`POST /api/runs` 请求体可带 `scheme`（兼容 `scheme_key`）；省略时沿用该批次已选定的方案，否则用默认方案。计算单一旦创建，`scheme` 与 `batch_key` 不可更改。
4. **两份方案并发送审只接一份**：同批次提交由 `batch_key` 唯一约束与行锁裁决。已有在途票（台账 `reserved`/`opened`）时，第二份提交无论是否同方案都得到 `409` 并带活动计算单 id；并发首次插入若遇 InnoDB 死锁（1213）或锁等待（1205），事务自动重试，重试后看到胜者台账并返回干净的 `409`（SQLite 的 `database is locked` 同样重试）。
5. **没读取盲测读数就失败，可以换方案**：口径校验、留样线以外的拟合建模都在盲测评分之前。此阶段失败的计算单为 `failed` 并附中文诊断，台账从 `reserved` 释放回 `open`、清空活动票、`released_count+1`，之后允许用另一方案重新提交。
6. **读数已取，中断只能接着评原方案**：执行器在调用盲测评分前先提交 `run.blind_opened_at` 并把台账置为 `opened`（「读数已取」提交点）。此后 worker 崩溃/租约过期由 `claim()` 按同一 `run_id`、同一 `scheme` 回收重跑；分析员也可 `POST /api/runs/{id}/resume`（别名 `/retry`）显式重新排队。恢复接口不接受方案或参数变更；台账 `opened` 期间同批任何新方案送审均为 `409`。
7. **过线才发布，没过线也能查结果**：门槛裁决（MAE ≤ 中位数基线×0.9 且 95% 覆盖 ≥ 0.5）写入 `run.gate_passed` 与 `result.gate`（含未过线原因）。过线才用全体实测点重建并发布候选点预测，候选包接口、复核签发与 `handoff.csv` 随之开放；未过线时计算单仍为 `succeeded`，`GET /api/runs/{id}` 可查 MAE、基线、覆盖率、门槛与全部盲测逐点明细，`GET /api/runs/{id}/csv` 导出盲测明细，但候选包与签发返回 `409`。评测终结后台账为 `consumed`，该批盲测机会用尽，重复送审/改选均 `409`，结果仍可查询。

台账状态机：`open → reserved → opened → consumed`；读数前失败由 `reserved` 释放回 `open`（可换方案），读数后中断停在 `opened`（只能恢复原单）。`GET /api/datasets/{id}/blind`（别名 `/blind-batch`）可随时查看状态；方案选定、排队、开读、过线/未过线、释放、恢复、签发等事件均写入 `GET /api/audit`。旧库启动时 `migrations.bootstrap.migrate` 会自动补齐新增列与新表。

```bash
# 以分析员登录后：比较拟合方案 -> 选定 -> 提交一次盲测
curl -fsS http://127.0.0.1:19527/api/datasets/<dataset_id>/fit-comparison \
  -H "Authorization: Bearer <token>" -X POST
curl -fsS http://127.0.0.1:19527/api/datasets/<dataset_id>/schemes \
  -H "Authorization: Bearer <token>" -H 'Content-Type: application/json' \
  -d '{"scheme":"mat32-aniso-19-11"}' -X POST
curl -fsS http://127.0.0.1:19527/api/runs \
  -H "Authorization: Bearer <token>" -H 'Content-Type: application/json' \
  -d '{"dataset_id":"<dataset_id>","label":"S09 一次盲测","parameter":57}' -X POST
```

## 启动

```bash
cp .env.example .env
docker compose up -d --build --wait
curl -fsS http://127.0.0.1:19527/healthz
```

API `http://127.0.0.1:19527`，OpenAPI 入口 `/docs`，数据库端口 `18027`（loopback）。
网关、FastAPI、计算 worker、MySQL 8、Redis 均由 Compose 管理。SQLAlchemy 负责持久化，scikit-learn/NumPy 与 SciPy 用于计算。

默认演示账号的邮箱为 `analyst@demo.local`、`reviewer@demo.local` 和 `viewer@demo.local`，统一密码 `Yangfan-demo-2026`。

| 角色 | 权限 |
|---|---|
| 分析员 `analyst` | 导入 CSV、提交计算、读取结果与导出 |
| 复核员 `reviewer` | 检查业务结果、签发或退回复核 |
| 观察员 `viewer` | 读取数据、计算、交接与审计 |

```bash
curl -fsS http://127.0.0.1:19527/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"email":"analyst@demo.local","password":"Yangfan-demo-2026"}'
```

携带返回的 `token`，以 `Authorization: Bearer <token>` 访问业务接口。

## 演示班次

种子数据 `垣岭_试验导雪栅S09样线_2026-11-29.csv` 的文件可从数据版本接口导出。

1. 07:38 录入垣岭_试验导雪栅S09样线_2026-11-29.csv，保留两条整样线盲测。
2. 07:55 汇总 32 点拟合、16 点盲测、10 点待补测，输入 57 cm 走廊深度线。
3. 08:04 核对独立样线 MAE 与区间覆盖，过门槛后重建曲面。
4. 08:12 核对 YL-P01 在 35 m 样线下风 29 m，预测下界超过 70 cm。
5. 08:20 将离开已测范围的 YL-P04 放入空白样带，YL-P03 维持巡点。
6. 08:32 签发 YL-P01，测深员的 YL-T35 样线包中出现下风向 29 m 测点。

## 维护

- 在容器内重播 seed，执行 `docker compose exec -T backend python -m scripts.seed_demo`。同内容只登记一次。
- 本地开发可安装 `backend/requirements.txt`，进入 `backend/` 后为 API 与 worker 设置相同的数据库和 Redis 连接，再分别运行 `uvicorn src.main:app` 和 `python -m src.worker`。
- `backend/src/business` 存放数据生成、核心算法和业务交接，`models/routes/services` 管理存储、认证、任务和复核，`scripts/seed_demo.py` 与 `migrations` 负责初始化。
- `BACKEND_PORT`、`DB_PORT` 控制本机端口，`SEED_DEMO` 控制启动演示数据，`DB_PASSWORD` 和 `JWT_SECRET` 配置连接与签名。部署时使用独立签名密钥及数据库密码，并关闭演示数据。
- `Role`、`Stage`、`Decision` 位于 `src/constants/workflow.py`，用于 JWT、运行响应和复核接口。
- 停止本项目用 `docker compose down`，保留数据库与计算产物命名卷。

本项目采用 MIT 许可，详见 LICENSE。
