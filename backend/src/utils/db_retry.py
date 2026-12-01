"""数据库瞬时冲突重试。

同一批次首次送审时，两个并发事务可能都在 ``blind_batches`` 唯一索引上
做锁定读并插入，InnoDB 会以死锁（1213）或锁等待超时（1205）牺牲其一；
SQLite 则可能报 "database is locked"。这类错误下事务已整体回滚，
重新开一个事务即可看到胜者已提交的台账行，随后由状态机裁决为 409。
业务级 HTTPException（409/422 等）不属于瞬时错误，直接抛出。
"""
import time

from fastapi import HTTPException
from sqlalchemy.exc import OperationalError

TRANSIENT_MYSQL_ERRNOS = {1213, 1205}


def is_transient_db_error(exc: BaseException) -> bool:
    if isinstance(exc, OperationalError):
        orig = getattr(exc, "orig", None)
        args = getattr(orig, "args", None)
        code = args[0] if args else None
        if code in TRANSIENT_MYSQL_ERRNOS:
            return True
        message = str(exc)
        if "database is locked" in message or "database table is locked" in message:
            return True
    return False


def run_with_retry(fn, attempts: int = 4, base_delay: float = 0.05):
    last_error = None
    for attempt in range(attempts):
        try:
            return fn()
        except HTTPException:
            raise
        except Exception as exc:  # noqa: BLE001 - 仅重试可识别的瞬时锁错误
            last_error = exc
            if not is_transient_db_error(exc) or attempt == attempts - 1:
                raise
            time.sleep(base_delay * (attempt + 1))
    raise last_error  # pragma: no cover
