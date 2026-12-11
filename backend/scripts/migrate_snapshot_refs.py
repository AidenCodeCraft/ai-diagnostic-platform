"""把黄金集里写坏的证据快照引用迁移到 `minio://`。

背景（实测踩坑）：回填脚本首版由 `save_snapshot` 返回本地**绝对路径**，于是在
宿主机跑出来的引用长这样：

    G:\\ai-diagnostic-platform\\backend\\data\\replay_snapshots\\golden\\1\\6a28052a2cba.json

这条引用把「哪台机器、哪个目录」写死进了样本。容器里既没有 G: 盘，工作目录也
是 `/app`，因此 `load_snapshot` 一律读不到——证据快照等于白拍。同时容器内
`/app/data/replay_snapshots` 不是挂载卷，运行时新写的本地快照会随镜像重建丢失。

因此本地文件只适合「单机开发兜底」，真实部署必须落到 MinIO。本脚本把存量
引用统一搬过去：

  1. 从旧引用里剥出相对键（`golden/{id}/{hash}.json`），逐个定位文件；
  2. 上传到 `MINIO_SNAPSHOT_BUCKET` 下的同名键；
  3. 引用改写为 `minio://{bucket}/{key}`。

幂等：已是 `minio://` 的跳过；本地文件找不到的只记一条 warn，引用保持不动
（宁可留个读不到的旧引用，也不要把它改成同样读不到的新引用）。

用法（容器内或本地 venv 均可）：
    python -m scripts.migrate_snapshot_refs              # 预演，只打印将做什么
    python -m scripts.migrate_snapshot_refs --commit     # 真正写库 + 上传
"""

from __future__ import annotations

import argparse
import io
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.database.session import SessionLocal
from app.models import GoldenSample
from app.services.quality import replay_snapshot


def _relative_key(reference: str) -> Optional[str]:
    """从各种形态的旧引用里剥出对象键；剥不出来返回 None。"""
    ref = str(reference or "").strip().replace("\\", "/")
    marker = "replay_snapshots/"
    index = ref.find(marker)
    if index < 0:
        return None
    key = ref[index + len(marker):].strip("/")
    return key or None


def _candidate_paths(key: str) -> List[Path]:
    """本地文件可能的位置：快照根目录、以及仓库 backend/data 下的历史目录。"""
    root = replay_snapshot._local_root()
    paths = [root / key]
    # 早先在 backend/ 目录下跑脚本，落到了另一处相对根；一并找一下
    backend_data = Path(__file__).resolve().parents[1] / "data" / "replay_snapshots"
    if backend_data != root:
        paths.append(backend_data / key)
    return paths


def migrate(commit: bool = False) -> List[Dict[str, Any]]:
    db = SessionLocal()
    report: List[Dict[str, Any]] = []
    try:
        samples = (
            db.query(GoldenSample)
            .filter(GoldenSample.replay_snapshot_ref.isnot(None))
            .order_by(GoldenSample.id.asc())
            .all()
        )
        bucket = replay_snapshot._bucket()
        client = replay_snapshot._client() if commit else None

        for sample in samples:
            ref = str(sample.replay_snapshot_ref or "")
            row: Dict[str, Any] = {"sample_id": sample.id, "old": ref}

            if ref.startswith("minio://"):
                row["action"] = "skip_already_minio"
                report.append(row)
                continue
            if ref.startswith("local://"):
                row["action"] = "skip_local_relative"
                report.append(row)
                continue

            key = _relative_key(ref)
            if key is None:
                row["action"] = "unparsed"
                report.append(row)
                continue

            path = next((p for p in _candidate_paths(key) if p.exists()), None)
            if path is None:
                row["action"] = "file_missing"
                row["key"] = key
                report.append(row)
                continue

            row["key"] = key
            row["size"] = path.stat().st_size
            row["new"] = f"minio://{bucket}/{key}"
            row["action"] = "migrated" if commit else "would_migrate"

            if commit:
                if client is None:
                    row["action"] = "no_minio_client"
                else:
                    body = path.read_bytes()
                    try:
                        client.put_object(
                            bucket, key, io.BytesIO(body), len(body),
                            content_type="application/json",
                        )
                    except Exception as exc:  # noqa: BLE001 - 单条失败不影响其余
                        row["action"] = "upload_failed"
                        row["error"] = str(exc)[:200]
                    else:
                        sample.replay_snapshot_ref = row["new"]
                        db.add(sample)
            report.append(row)

        if commit:
            db.commit()
    finally:
        db.close()
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="迁移证据快照引用到 minio://")
    parser.add_argument("--commit", action="store_true", help="真正上传并写库（缺省只预演）")
    args = parser.parse_args()

    report = migrate(commit=args.commit)
    summary: Dict[str, int] = {}
    for row in report:
        summary[row["action"]] = summary.get(row["action"], 0) + 1

    for row in report:
        if row["action"] in ("migrated", "would_migrate", "upload_failed", "file_missing", "unparsed"):
            print(f"[{row['action']}] sample={row['sample_id']} key={row.get('key')}")
            if row.get("error"):
                print(f"         error={row['error']}")

    print("\n=== 汇总 ===")
    for action, count in sorted(summary.items()):
        print(f"{action}: {count}")
    print("模式：" + ("COMMIT（已写库）" if args.commit else "DRY-RUN（未写库）"))
    return 0 if not any(r["action"] in ("upload_failed", "unparsed") for r in report) else 1


if __name__ == "__main__":
    sys.exit(main())
