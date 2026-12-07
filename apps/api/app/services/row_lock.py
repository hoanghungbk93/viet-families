from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession


async def lock_rows(session: AsyncSession, model, ids: Iterable[int]) -> None:
    """SELECT ... FOR UPDATE theo id tăng dần (tránh deadlock khi hai request khoá chéo)."""
    ordered = sorted({int(i) for i in ids if i is not None})
    if not ordered:
        return
    await session.execute(select(model.id).where(model.id.in_(ordered)).order_by(model.id).with_for_update())
