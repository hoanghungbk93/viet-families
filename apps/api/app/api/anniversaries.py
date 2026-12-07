from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import current_membership
from app.core.db import get_session
from app.core.timeutil import vn_today
from app.models import Membership, Person
from app.schemas.people import AnniversaryOut
from app.services.lunar import anniversary_date, solar_to_lunar

router = APIRouter(tags=["anniversaries"])


@router.get("/anniversaries", response_model=list[AnniversaryOut])
async def anniversaries(
    year: int | None = Query(None, ge=1900, le=2100, description="Năm âm; mặc định là năm âm hiện tại"),
    m: Membership = Depends(current_membership),
    session: AsyncSession = Depends(get_session),
):
    lunar_year = year if year is not None else solar_to_lunar(vn_today()).year
    people = (
        await session.execute(
            select(Person).where(
                Person.group_id == m.group_id,
                Person.is_deceased.is_(True),
                Person.death_lunar_day.is_not(None),
                Person.death_lunar_month.is_not(None),
            )
        )
    ).scalars()
    out = []
    for p in people:
        if p.death_lunar_year is not None and p.death_lunar_year >= lunar_year:
            continue  # chưa có giỗ trước hoặc trong năm mất
        d = anniversary_date(p.death_lunar_day, p.death_lunar_month, p.death_is_leap_month, lunar_year)
        out.append(
            AnniversaryOut(
                person_id=p.id, full_name=p.full_name, lunar_day=p.death_lunar_day, lunar_month=p.death_lunar_month, date=d
            )
        )
    out.sort(key=lambda a: (a.date, a.person_id))
    return out
