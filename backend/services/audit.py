"""操作审计写入（S29）。

设计要点：
  - audit() 只做 `db.add()`，**不自行 commit**——与调用方主事务同生共死：
    主操作成功提交时审计一并落库；主操作回滚（如唯一索引冲突）时审计也不会
    留下「做了一半」的假记录。
  - 调用约定：在主逻辑成功路径的 `await db.commit()` **之前**调用。
  - 自身绝不抛异常：审计失败静默（logger.exception），不能反噬业务。
"""
import json
import logging
from typing import Any, Optional

from models.audit import AuditLog

logger = logging.getLogger("audit")

# detail 字段长度上限，防止误把大对象塞进来撑爆表
_DETAIL_MAX = 2000


async def audit(db, actor: str, action: str, target_type: str,
                target_id: Optional[str] = None, detail: Optional[Any] = None) -> None:
    """往当前事务追加一条审计记录。不 commit，不抛异常。"""
    try:
        detail_str = None
        if detail is not None:
            try:
                detail_str = json.dumps(detail, ensure_ascii=False, default=str)
            except (TypeError, ValueError):
                detail_str = str(detail)
            if len(detail_str) > _DETAIL_MAX:
                detail_str = detail_str[:_DETAIL_MAX] + "...(truncated)"
        db.add(AuditLog(
            actor=actor or "",
            action=action,
            target_type=target_type,
            target_id=str(target_id) if target_id is not None else None,
            detail=detail_str,
        ))
    except Exception:  # noqa: BLE001 —— 审计绝不能反噬业务
        logger.exception("[audit] 写入失败 action=%s target=%s/%s",
                         action, target_type, target_id)
