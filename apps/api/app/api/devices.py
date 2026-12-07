from fastapi import APIRouter, Depends, Path, Response
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import current_membership, current_user
from app.core.db import get_session
from app.core.errors import AppError
from app.models import DeviceToken, Membership, Person, ReminderPref, User
from app.models.base import utcnow
from app.schemas.notify import DeviceIn, ReminderPrefIn, ReminderPrefOut

router = APIRouter(tags=["notify"])


@router.put("/devices", status_code=204)
async def put_device(body: DeviceIn, user: User = Depends(current_user), session: AsyncSession = Depends(get_session)) -> Response:
    ins = pg_insert(DeviceToken).values(user_id=user.id, platform=body.platform, expo_token=body.expo_token, updated_at=utcnow())
    await session.execute(
        ins.on_conflict_do_update(
            index_elements=[DeviceToken.expo_token],
            set_={"user_id": ins.excluded.user_id, "platform": ins.excluded.platform, "updated_at": ins.excluded.updated_at},
        )
    )
    await session.commit()
    return Response(status_code=204)


@router.delete("/devices/{expo_token}", status_code=204)
async def delete_device(
    expo_token: str = Path(max_length=200), user: User = Depends(current_user), session: AsyncSession = Depends(get_session)
) -> Response:
    await session.execute(delete(DeviceToken).where(DeviceToken.expo_token == expo_token, DeviceToken.user_id == user.id))
    await session.commit()
    return Response(status_code=204)


@router.get("/reminder-prefs", response_model=list[ReminderPrefOut])
async def list_prefs(user: User = Depends(current_user), session: AsyncSession = Depends(get_session)):
    rows = await session.execute(select(ReminderPref).where(ReminderPref.user_id == user.id).order_by(ReminderPref.id))
    return rows.scalars().all()


@router.put("/reminder-prefs", response_model=ReminderPrefOut)
async def put_pref(
    body: ReminderPrefIn, m: Membership = Depends(current_membership), session: AsyncSession = Depends(get_session)
) -> ReminderPrefOut:
    if body.person_id is not None:
        owner = (await session.execute(select(Person.group_id).where(Person.id == body.person_id))).scalar_one_or_none()
        if owner != m.group_id:
            raise AppError("person_not_found", "Không tìm thấy người này", 404)
    ins = pg_insert(ReminderPref).values(
        user_id=m.user_id, group_id=m.group_id, kind=body.kind, person_id=body.person_id, enabled=body.enabled
    )
    await session.execute(
        ins.on_conflict_do_update(constraint="uq_reminder_prefs_user_kind_person", set_={"enabled": ins.excluded.enabled, "group_id": ins.excluded.group_id})
    )
    await session.commit()
    return ReminderPrefOut(kind=body.kind, person_id=body.person_id, enabled=body.enabled)
