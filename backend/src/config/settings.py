import os
from pathlib import Path

from redis import Redis
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

DATABASE_URL = os.environ["DATABASE_URL"]
_engine_kwargs = {"pool_pre_ping": True, "pool_recycle": 240}
if DATABASE_URL.startswith("sqlite"):
    # 本地/测试用 SQLite：允许多线程共用连接并等待写锁，生产仍走 MySQL。
    _engine_kwargs["connect_args"] = {"check_same_thread": False, "timeout": 30}
engine = create_engine(DATABASE_URL, **_engine_kwargs)
Session = sessionmaker(engine, expire_on_commit=False)
redis = Redis.from_url(os.environ["REDIS_URL"], socket_timeout=3, socket_connect_timeout=3)
JWT_SECRET = os.environ["JWT_SECRET"]
JWT_ISSUER = os.environ["JWT_ISSUER"]
ARTIFACTS = Path(os.getenv("ARTIFACTS_DIR", "/artifacts"))
try:
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
except OSError:
    # 只读/无权限环境（如本地测试未指定产物目录）不阻断应用导入。
    pass
SEED_DEMO = os.getenv("SEED_DEMO", "false").lower() == "true"
