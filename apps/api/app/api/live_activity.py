from fastapi import APIRouter, Depends, Path, Response
from sqlalchemy import case, delete, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import current_user
from app.core.db import get_session
from app.models import LiveActivityToken, User
from app.models.base import utcnow
from app.schemas.notify import LiveActivityTokenIn

router = APIRouter(prefix="/live-activity", tags=["live-activity"])


@router.put("/tokens", status_code=204)
async def put_token(body: LiveActivityTokenIn, user: User = Depends(current_user), session: AsyncSession = Depends(get_session)) -> Response:
    """Upsert theo token: token chuyển sang người đăng nhập sau (đổi người dùng trên cùng một máy)."""
    tbl = LiveActivityToken.__table__
    ins = pg_insert(LiveActivityToken).values(
        user_id=user.id, kind=body.kind, token=body.token.lower(), activity_key=body.activity_key, updated_at=utcnow()
    )
    await session.execute(
        ins.on_conflict_do_update(
            index_elements=[LiveActivityToken.token],
            set_={
                "user_id": ins.excluded.user_id,
                "kind": ins.excluded.kind,
                "activity_key": ins.excluded.activity_key,
                # đổi chủ thì xoá lịch sử đã gửi; cùng chủ đăng ký lại (mỗi lần mở app) thì giữ, kẻo bật thẻ lần nữa
                "sent": case((tbl.c.user_id != ins.excluded.user_id, text("'{}'::jsonb")), else_=tbl.c.sent),
                "updated_at": ins.excluded.updated_at,
            },
        )
    )
    await session.commit()
    return Response(status_code=204)


@router.delete("/tokens/{token}", status_code=204)
async def delete_token(
    token: str = Path(max_length=200), user: User = Depends(current_user), session: AsyncSession = Depends(get_session)
) -> Response:
    await session.execute(delete(LiveActivityToken).where(LiveActivityToken.token == token.lower(), LiveActivityToken.user_id == user.id))
    await session.commit()
    return Response(status_code=204)
