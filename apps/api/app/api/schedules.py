from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import DbId, current_membership, current_user, if_match
from app.core.db import get_session
from app.core.errors import AppError
from app.core.timeutil import BoundedDate
from app.models import Membership, Person, Schedule, ScheduleException, User
from app.models.base import utcnow
from app.schemas.schedules import (
    ExceptionIn,
    ExceptionOut,
    OccurrenceOut,
    ScheduleIn,
    ScheduleOut,
    SchedulePatch,
    check_times_and_range,
)
from app.services.audit import record_audit
from app.services.occurrences import expand_occurrences

router = APIRouter(tags=["schedules"])

MAX_RANGE_DAYS = 62


def _not_found() -> AppError:
    return AppError("not_found", "Không tìm thấy", 404)


def _conflict() -> AppError:
    return AppError("version_conflict", "Người khác vừa sửa, hãy tải lại", 409)


async def _load(session: AsyncSession, group_id: int, schedule_id: int) -> Schedule:
    s = (
        await session.execute(select(Schedule).where(Schedule.id == schedule_id, Schedule.group_id == group_id))
    ).scalar_one_or_none()
    if s is None:
        raise _not_found()
    return s


async def _out(session: AsyncSession, schedules: list[Schedule]) -> list[ScheduleOut]:
    by_schedule: dict[int, list[ScheduleException]] = {s.id: [] for s in schedules}
    if schedules:
        rows = (
            await session.execute(
                select(ScheduleException)
                .where(ScheduleException.schedule_id.in_(by_schedule))
                .order_by(ScheduleException.date, ScheduleException.id)
            )
        ).scalars()
        for e in rows:
            by_schedule[e.schedule_id].append(e)
    result = []
    for s in schedules:
        item = ScheduleOut.model_validate(s)
        item.exceptions = [ExceptionOut.model_validate(e) for e in by_schedule[s.id]]
        result.append(item)
    return result


@router.get("/schedules", response_model=list[ScheduleOut])
async def list_schedules(
    person_id: int | None = Query(None, ge=1, le=2**63 - 1),
    m: Membership = Depends(current_membership),
    session: AsyncSession = Depends(get_session),
):
    q = select(Schedule).where(Schedule.group_id == m.group_id).order_by(Schedule.weekday, Schedule.start_time, Schedule.id)
    if person_id is not None:
        q = q.where(Schedule.person_id == person_id)
    return await _out(session, list((await session.execute(q)).scalars()))


@router.post("/schedules", status_code=201, response_model=ScheduleOut)
async def create_schedule(
    body: ScheduleIn,
    user: User = Depends(current_user),
    m: Membership = Depends(current_membership),
    session: AsyncSession = Depends(get_session),
):
    owner = (
        await session.execute(select(Person.id).where(Person.id == body.person_id, Person.group_id == m.group_id))
    ).first()
    if owner is None:
        raise _not_found()
    s = Schedule(group_id=m.group_id, **body.model_dump())
    session.add(s)
    try:
        await session.flush()
    except IntegrityError:  # người vừa bị xoá giữa lúc kiểm và lúc lưu
        await session.rollback()
        raise _not_found() from None
    record_audit(session, user.id, "schedule.create", "schedule", s.id, {"group_id": m.group_id})
    await session.commit()
    return (await _out(session, [s]))[0]


@router.get("/schedules/{schedule_id}", response_model=ScheduleOut)
async def get_schedule(schedule_id: DbId, m: Membership = Depends(current_membership), session: AsyncSession = Depends(get_session)):
    return (await _out(session, [await _load(session, m.group_id, schedule_id)]))[0]


@router.patch("/schedules/{schedule_id}", response_model=ScheduleOut)
async def patch_schedule(
    schedule_id: DbId,
    body: SchedulePatch,
    version: int = Depends(if_match),
    user: User = Depends(current_user),
    m: Membership = Depends(current_membership),
    session: AsyncSession = Depends(get_session),
):
    s = await _load(session, m.group_id, schedule_id)
    if s.version != version:
        raise _conflict()
    changes = body.model_dump(exclude_unset=True)
    if not changes:
        return (await _out(session, [s]))[0]
    merged = {k: getattr(s, k) for k in ("start_time", "end_time", "valid_from", "valid_to")} | changes
    try:
        check_times_and_range(
            merged["start_time"], merged["end_time"], merged["valid_from"], merged["valid_to"]
        )
    except ValueError as e:
        raise AppError("validation_error", str(e), 422) from None
    updated = (
        await session.execute(
            update(Schedule)
            .where(Schedule.id == schedule_id, Schedule.group_id == m.group_id, Schedule.version == version)
            .values(**changes, version=Schedule.version + 1, updated_at=utcnow())
            .returning(Schedule.id)
            .execution_options(synchronize_session=False)
        )
    ).first()
    if updated is None:
        await session.rollback()
        raise _conflict()
    record_audit(session, user.id, "schedule.update", "schedule", schedule_id, {"fields": sorted(changes)})
    await session.commit()
    await session.refresh(s)
    return (await _out(session, [s]))[0]


@router.delete("/schedules/{schedule_id}", status_code=204)
async def delete_schedule(
    schedule_id: DbId,
    version: int = Depends(if_match),
    user: User = Depends(current_user),
    m: Membership = Depends(current_membership),
    session: AsyncSession = Depends(get_session),
):
    s = await _load(session, m.group_id, schedule_id)
    if s.version != version:
        raise _conflict()
    deleted = (
        await session.execute(
            delete(Schedule)
            .where(Schedule.id == schedule_id, Schedule.group_id == m.group_id, Schedule.version == version)
            .returning(Schedule.id)
        )
    ).first()
    if deleted is None:
        await session.rollback()
        raise _conflict()
    record_audit(session, user.id, "schedule.delete", "schedule", schedule_id, {"group_id": m.group_id})
    await session.commit()
    return Response(status_code=204)


@router.post("/schedules/{schedule_id}/exceptions", status_code=201, response_model=ExceptionOut)
async def create_exception(
    schedule_id: DbId,
    body: ExceptionIn,
    user: User = Depends(current_user),
    m: Membership = Depends(current_membership),
    session: AsyncSession = Depends(get_session),
):
    s = await _load(session, m.group_id, schedule_id)
    if body.date.isoweekday() != s.weekday:
        raise AppError("exception_wrong_weekday", "Ngày này không trùng thứ của tiết học", 422)
    if body.date < s.valid_from or (s.valid_to is not None and body.date > s.valid_to):
        raise AppError("exception_out_of_range", "Ngày này nằm ngoài thời gian hiệu lực của tiết học", 422)
    e = ScheduleException(schedule_id=s.id, **body.model_dump())
    session.add(e)
    try:
        await session.flush()
    except IntegrityError:
        await session.rollback()
        raise AppError("exception_exists", "Ngày này đã có ngày nghỉ hoặc học bù", 409) from None
    record_audit(session, user.id, "schedule_exception.create", "schedule", s.id, {"exception_id": e.id})
    await session.commit()
    return e


@router.delete("/schedules/{schedule_id}/exceptions/{exception_id}", status_code=204)
async def delete_exception(
    schedule_id: DbId,
    exception_id: DbId,
    user: User = Depends(current_user),
    m: Membership = Depends(current_membership),
    session: AsyncSession = Depends(get_session),
):
    s = await _load(session, m.group_id, schedule_id)
    deleted = (
        await session.execute(
            delete(ScheduleException)
            .where(ScheduleException.id == exception_id, ScheduleException.schedule_id == s.id)
            .returning(ScheduleException.id)
        )
    ).first()
    if deleted is None:
        raise _not_found()
    record_audit(session, user.id, "schedule_exception.delete", "schedule", s.id, {"exception_id": exception_id})
    await session.commit()
    return Response(status_code=204)


@router.get("/occurrences", response_model=list[OccurrenceOut])
async def list_occurrences(
    from_: Annotated[BoundedDate, Query(alias="from")],
    to: Annotated[BoundedDate, Query()],
    person_id: int | None = Query(None, ge=1, le=2**63 - 1),
    m: Membership = Depends(current_membership),
    session: AsyncSession = Depends(get_session),
):
    if to < from_:
        raise AppError("invalid_range", "Ngày kết thúc phải từ ngày bắt đầu trở đi", 422)
    if (to - from_).days + 1 > MAX_RANGE_DAYS:
        raise AppError("range_too_long", f"Chỉ xem tối đa {MAX_RANGE_DAYS} ngày một lần", 422)
    q = select(Schedule).where(Schedule.group_id == m.group_id)
    if person_id is not None:
        q = q.where(Schedule.person_id == person_id)
    schedules = list((await session.execute(q)).scalars())
    exceptions = []
    if schedules:
        exceptions = list(
            (
                await session.execute(
                    select(ScheduleException).where(
                        ScheduleException.schedule_id.in_([s.id for s in schedules]),
                        ScheduleException.date.between(from_, to),
                    )
                )
            ).scalars()
        )
    return expand_occurrences(schedules, exceptions, from_, to)
