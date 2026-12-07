from fastapi import APIRouter, Depends, Path, Response
from sqlalchemy import case, delete, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import current_user
from app.core.db import get_session
from app.core.errors import AppError
from app.core.timeutil import vn_today
from app.models import LiveActivityToken, Membership, Schedule, User
from app.models.base import utcnow
from app.schemas.notify import LiveActivityTokenIn, parse_activity_key
from app.services.live_activity import KEY_WINDOW_DAYS

MAX_UPDATE_TOKENS = 20

router = APIRouter(prefix="/live-activity", tags=["live-activity"])


@router.put("/tokens", status_code=204)
async def put_token(body: LiveActivityTokenIn, user: User = Depends(current_user), session: AsyncSession = Depends(get_session)) -> Response:
    """Upsert theo token: token chuyển sang người đăng nhập sau (đổi người dùng trên cùng một máy)."""
    if body.kind == "update":
        sid, day = parse_activity_key(body.activity_key)  # type: ignore[misc]  # đã kiểm ở schema
        if abs((day - vn_today()).days) > KEY_WINDOW_DAYS:
            raise AppError("activity_key_out_of_range", "Buổi học quá xa hôm nay", 422)
        group_id = (await session.execute(select(Schedule.group_id).where(Schedule.id == sid))).scalar_one_or_none()
        member = group_id is not None and (
            await session.execute(select(Membership.id).where(Membership.group_id == group_id, Membership.user_id == user.id))
        ).first()
        if not member:
            raise AppError("schedule_not_found", "Không tìm thấy lịch học", 404)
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
    if body.kind == "update":  # chặn làm ngập job tắt thẻ: giữ MAX_UPDATE_TOKENS token mới nhất
        keep = select(LiveActivityToken.id).where(LiveActivityToken.user_id == user.id, LiveActivityToken.kind == "update").order_by(
            LiveActivityToken.updated_at.desc(), LiveActivityToken.id.desc()
        ).limit(MAX_UPDATE_TOKENS)
        await session.execute(
            delete(LiveActivityToken).where(
                LiveActivityToken.user_id == user.id, LiveActivityToken.kind == "update", LiveActivityToken.id.not_in(keep)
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
