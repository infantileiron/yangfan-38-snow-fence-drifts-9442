from datetime import datetime

from sqlalchemy import Boolean, ForeignKey, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from src.models.base import Base, new_id, utcnow


# 批次盲测台账状态机：
# open      尚无在途/已消耗的盲测票（或读数前失败已释放），可送审方案
# reserved  已受理盲测计算单，但尚未持久化「盲测读数已取」标记
# opened    盲测读数已读取，评测进行中/中断可恢复，只能续评原方案
# consumed  评测已终结（过线发布或未过线留档），该批次唯一盲测机会已用完
BATCH_OPEN = "open"
BATCH_RESERVED = "reserved"
BATCH_OPENED = "opened"
BATCH_CONSUMED = "consumed"

ACTIVE_STATES = (BATCH_RESERVED, BATCH_OPENED)


class BlindBatch(Base):
    __tablename__ = "blind_batches"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    # 与文件名、行序无关的批次内容指纹（csv_data.digest 的规范哈希）。
    batch_key: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    dataset_id: Mapped[str] = mapped_column(ForeignKey("datasets.id"), index=True)
    state: Mapped[str] = mapped_column(String(20), default=BATCH_OPEN, index=True)
    # 拟合样线比较后明确选定的方案（可能先于送审写入）。
    selected_scheme: Mapped[str | None] = mapped_column(String(60), nullable=True)
    # 当前/最近一张盲测计算单所绑定的方案；方案在计算单创建后不可更改。
    scheme: Mapped[str | None] = mapped_column(String(60), nullable=True)
    active_run_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    blind_tickets: Mapped[int] = mapped_column(Integer, default=0)
    released_count: Mapped[int] = mapped_column(Integer, default=0)
    gate_passed: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(default=utcnow, onupdate=utcnow)
