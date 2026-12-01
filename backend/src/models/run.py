from datetime import datetime

from sqlalchemy import Boolean, JSON, ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from src.constants.workflow import Stage
from src.models.base import Base, new_id, utcnow


class Run(Base):
    __tablename__ = "runs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    dataset_id: Mapped[str] = mapped_column(ForeignKey("datasets.id"), index=True)
    # 该计算单使用的拟合方案键；创建后不可变，恢复时只能沿用原方案。
    scheme: Mapped[str | None] = mapped_column(String(60), nullable=True, index=True)
    # 所属观测批次的规范内容指纹（与 BlindBatch.batch_key 对应）。
    batch_key: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    label: Mapped[str] = mapped_column(String(100))
    parameter: Mapped[float]
    actor: Mapped[str] = mapped_column(String(160))
    status: Mapped[str] = mapped_column(String(20), default=Stage.QUEUED.value, index=True)
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    artifact: Mapped[str | None] = mapped_column(String(100))
    error: Mapped[str | None] = mapped_column(Text)
    lease: Mapped[str | None] = mapped_column(String(36))
    attempts: Mapped[int] = mapped_column(default=0)
    # 盲测读数已被消费的提交点；为空表示仍处于读数前阶段。
    blind_opened_at: Mapped[datetime | None]
    # 盲测门槛裁决；None 表示尚未评测，True 过线并发布，False 未过线仅留档。
    gate_passed: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
