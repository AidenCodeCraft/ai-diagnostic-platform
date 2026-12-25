# 部署指南

## 一键启动

```bash
cd deploy
docker compose up -d --build
```

启动后浏览器打开 **http://localhost** 即可使用。

## 服务列表

| 服务 | 端口 | 说明 |
|------|------|------|
| Frontend (Nginx) | 80 | Vue3 Web 应用 |
| Backend (FastAPI) | 8000 | REST API + 日志文件 (`logs/app.log`) |
| Worker | - | 异步任务处理器（当前为 keep-alive 占位，Celery 待接入；已禁用容器 healthcheck） |
| Beat | - | Celery Beat 定时调度器（每小时投递手机交接终态记录保留期清理任务） |
| PostgreSQL | 5432 | 主数据库 |
| Redis | 6379 | 缓存 / Celery broker |
| Milvus (standalone) | 19530 / 9091 | 向量数据库（内嵌 etcd + local storage，v2.4.0） |
| MinIO | 9000 / 9001 | 对象存储（S3 API / Web Console） |
| Prometheus / Grafana | 9090 / 3000 | 监控采集 / 可视化 |

## 验证

```bash
curl http://localhost:8000/health                        # → {"status":"ok"}
curl http://localhost:8000/api/v1/vector/health          # → milvus_available=true；embedding_provider 为真实 provider
curl -s -o /dev/null -w "%{http_code}\n" http://localhost:9091/healthz   # Milvus → 200
curl -s -o /dev/null -w "%{http_code}\n" http://localhost:9000/minio/health/live  # MinIO → 200
```

浏览器访问 http://localhost

> 首次部署说明：`diagnostic-logs` / `knowledge-images` bucket 由后端启动时自动创建
> （`LogStorage` / `KnowledgeImageStorage`）；若运行用户无 `s3:CreateBucket` 权限，
> 需由管理员预先创建这两个 bucket。生产务必修改 MinIO 默认口令。

## 本地 BGE 嵌入（容器内）

基础 compose 的 `EMBEDDING_HASH_FALLBACK=false`：后端镜像默认**不含** torch/sentence-transformers，
若既无本地 BGE 也没配 `EMBEDDING_API_URL/KEY`，向量服务会直接报错，不会静默回退哈希向量。
当前生产口径为 `BAAI/bge-large-zh-v1.5`、**1024 维**、集合 `knowledge_chunks_v3`。

### 方式一：后端进程内加载 BGE（`docker-compose.bge.yml`）

```bash
# 前置：宿主机已缓存 BAAI/bge-large-zh-v1.5（约 1.3GB）
$env:HF_CACHE_DIR = "$env:USERPROFILE\.cache\huggingface"        # PowerShell
export HF_CACHE_DIR="$HOME/.cache/huggingface"                   # Linux/macOS

docker compose -f docker-compose.yml -f docker-compose.bge.yml config -q
docker compose -f docker-compose.yml -f docker-compose.bge.yml up -d --build backend worker

# 验收：应输出 BGEEmbedder 1024
docker compose -f docker-compose.yml -f docker-compose.bge.yml exec backend \
  python -c "from app.services.knowledge.embedding import get_embedder; e=get_embedder(); print(e.provider_name, e.dimension)"
curl http://localhost:8000/api/v1/vector/health   # → is_semantic=true, embedding_dimension=1024
```

覆盖文件设置 `INSTALL_ML=true`（镜像 +2 GB 以上）、`EMBEDDING_PROVIDER=local`、
`EMBEDDING_LOAD_TIMEOUT=180`、`HF_HUB_OFFLINE=1`、`TRANSFORMERS_OFFLINE=1`，并只读挂载 HF 缓存。

### 方式二：独立 TEI 服务（`docker-compose.embedding.yml`）

把 embedding 拆成容器，后端保持精简镜像，通过 OpenAI 兼容 `/v1/embeddings` 调用：

```bash
docker compose -f docker-compose.yml -f docker-compose.embedding.yml up -d --build backend worker embedding
curl -s -X POST http://localhost:8080/v1/embeddings -H "Content-Type: application/json" \
  -d '{"model":"BAAI/bge-large-zh-v1.5","input":["USB 设备超时无响应"]}'
```

该模板同样使用 `BAAI/bge-large-zh-v1.5` / 1024 维，与 `knowledge_chunks_v3` 一致；
`EMBEDDING_API_KEY` 默认为 `dummy`（本地 TEI 无鉴权，但代码要求非空）。
两种覆盖文件**不要同时叠加**。

切换 embedding 后必须重建向量索引：

```bash
curl -s -X POST http://localhost:8000/api/v1/vector/reindex-all
```

回滚：不叠加覆盖文件，重新 `docker compose up -d --build backend worker`；如需禁用向量检索，将 `MILVUS_ENABLED=false`。

## 镜像版本与离线部署

- compose 中所有服务镜像均固定 tag（禁止 `:latest`）；升级时同步更新 tag 并重新验证。
- 生产/CI 建议进一步固定 digest：`docker inspect --format '{{index .RepoDigests 0}}' <image>`，
  将 `image:` 写成 `<repo>@sha256:...`。已验证示例：
  `minio/minio@sha256:14cea493d9a34af32f524e538b8346cf79f3321eff8e708c1e2960462bd8936e`。
- Docker Hub 不可达时：配置 registry mirror（见「故障排查」），或在内网 registry 推送后改 image 地址，
  或 `docker save` / `docker load` 离线导入镜像（含 `deploy-backend`/`deploy-worker` 本地构建产物）。


## 故障排查

### Docker Hub 网络不通

配置镜像加速器：Docker Desktop → Settings → Docker Engine，添加：

```json
{
  "registry-mirrors": [
    "https://docker.1ms.run",
    "https://docker.xuanyuan.me"
  ]
}
```

点击 Apply & Restart 后重试。

### 端口冲突

如果 80/8000 端口被占用：

```bash
# 修改 docker-compose.yml 中的端口映射
ports:
  - "8080:80"    # 改为 8080
```

### 清理重建

```bash
docker compose down -v     # 停止并删除所有数据
docker compose up -d --build
```

## 生产配置

### 环境变量

编辑 `docker-compose.yml` 中的 `backend.environment`：

| 变量 | 默认值 | 说明 |
|------|--------|------|
| `LLM_PROVIDER` | 空（须配置真实模型） | 优先使用管理后台保存的模型；也可设为 `deepseek` 并通过环境变量配置 |
| `DEEPSEEK_API_KEY` | | 设置 DeepSeek API Key |
| `DEEPSEEK_MODEL` | `deepseek-chat` | 模型名称 |

### 手机交接草稿保留期清理（内部试点）

移动交接仅做保留期清理与运维配置，不改变一次性领取码、领取、撤销的安全语义。
`claimed` / `revoked` / `expired` 记录自终态时间（领取优先，其次撤销，最后过期）起
**严格超过**保留期后，由 Celery Beat 每小时投递 `maintenance.mobile_handoff_cleanup`
给 worker 物理删除；仍有效未领取、未过期或锁定但未过期的记录不会被删除。
清理日志只含删除数量与交接 ID，不含码、哈希、摘要或 OCR；重复执行幂等。

| 变量 | 默认值 | 范围 | 说明 |
|------|--------|------|------|
| `MOBILE_HANDOFF_TTL_SECONDS` | `900` | 1..86400 | 交接有效期（秒） |
| `MOBILE_HANDOFF_CODE_LENGTH` | `6` | 6..12 | 一次性数字领取码长度 |
| `MOBILE_HANDOFF_MAX_ATTEMPTS` | `5` | 1..20 | 最大错码次数，达到后锁死需撤销重发 |
| `MOBILE_HANDOFF_RETAIN_SECONDS` | `604800`（7 天） | 0..31536000 | 终态记录保留期（秒），`0` 表示终态后立即允许清理；非法/越界值记 warning 并回落默认值 |

在 `deploy/.env` 设置后重启 `worker`（API 的创建/领取参数同样按环境变量读取，修改后重启 `backend`）；
Beat 只负责投递，需保持一个 worker 运行。手动触发一次：

```bash
docker compose exec worker celery -A app.worker.celery_app:celery_app call maintenance.mobile_handoff_cleanup
```

首次启用或更新调度代码后需重建并启动 `beat`（`docker compose up -d --build` 与 `deploy/rebuild.ps1`
的 `all` 已包含）：`docker compose up -d --build beat`。

也可在运维脚本中调用 `app.services.chat.mobile_handoff_service.cleanup_terminal_handoffs(db)`
（默认按环境配置，可显式传 `now` / `retention_seconds` / `batch_size`）。

### 扩展

```yaml
backend:
  deploy:
    replicas: 3
```

## 本地开发

```bash
# 后端
cd backend
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000

# 前端
cd apps/web
npm install
npm run dev
```
