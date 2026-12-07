from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import DbId, current_membership, current_user, if_match
from app.core.db import get_session
from app.core.errors import AppError
from app.models import Group, Membership, Person, Relationship, Schedule, User
from app.models.base import utcnow
from app.schemas.people import (
    DEATH_FIELDS,
    FamilyTreeOut,
    PeoplePage,
    PersonIn,
    PersonOut,
    PersonPatch,
    RelationshipIn,
    RelationshipOut,
    validate_death,
)
from app.services.audit import record_audit

router = APIRouter(tags=["people"])

_ANCESTOR_HIT = text(
    """
    WITH RECURSIVE anc(id) AS (
        SELECT a_person_id FROM relationships
        WHERE kind = 'parent_child' AND group_id = :g AND b_person_id = :start
        UNION
        SELECT r.a_person_id FROM relationships r JOIN anc ON r.b_person_id = anc.id
        WHERE r.kind = 'parent_child' AND r.group_id = :g
    )
    SELECT 1 FROM anc WHERE id = :target LIMIT 1
    """
)


def _not_found() -> AppError:
    return AppError("not_found", "Không tìm thấy", 404)


def _conflict() -> AppError:
    return AppError("version_conflict", "Người khác vừa sửa, hãy tải lại", 409)


async def person_in_use(session: AsyncSession, person_id: int) -> str | None:
    """Mã lỗi nếu người này còn được dùng ở nơi khác, không thì None."""
    if (await session.execute(select(Schedule.id).where(Schedule.person_id == person_id).limit(1))).first():
        return "person_has_schedules"
    return None


async def _load(session: AsyncSession, group_id: int, person_id: int) -> Person:
    p = (
        await session.execute(select(Person).where(Person.id == person_id, Person.group_id == group_id))
    ).scalar_one_or_none()
    if p is None:
        raise _not_found()
    return p


@router.get("/people", response_model=PeoplePage)
async def list_people(
    cursor: int | None = Query(None, ge=0, le=2**63 - 1),
    limit: int = Query(50, ge=1, le=200),
    m: Membership = Depends(current_membership),
    session: AsyncSession = Depends(get_session),
):
    q = select(Person).where(Person.group_id == m.group_id).order_by(Person.id).limit(limit + 1)
    if cursor:
        q = q.where(Person.id > cursor)
    rows = list((await session.execute(q)).scalars())
    more = len(rows) > limit
    rows = rows[:limit]
    return PeoplePage(items=rows, next_cursor=rows[-1].id if more else None)


@router.post("/people", status_code=201, response_model=PersonOut)
async def create_person(
    body: PersonIn,
    user: User = Depends(current_user),
    m: Membership = Depends(current_membership),
    session: AsyncSession = Depends(get_session),
):
    fields = body.model_dump()
    fields.update(validate_death(fields))
    person = Person(group_id=m.group_id, **fields)
    session.add(person)
    await session.flush()
    record_audit(session, user.id, "person.create", "person", person.id, {"group_id": m.group_id})
    await session.commit()
    return person


@router.get("/people/{person_id}", response_model=PersonOut)
async def get_person(person_id: DbId, m: Membership = Depends(current_membership), session: AsyncSession = Depends(get_session)):
    return await _load(session, m.group_id, person_id)


@router.patch("/people/{person_id}", response_model=PersonOut)
async def patch_person(
    person_id: DbId,
    body: PersonPatch,
    version: int = Depends(if_match),
    user: User = Depends(current_user),
    m: Membership = Depends(current_membership),
    session: AsyncSession = Depends(get_session),
):
    person = await _load(session, m.group_id, person_id)
    if person.version != version:
        raise _conflict()
    changes = body.model_dump(exclude_unset=True)
    if not changes:
        return person
    if "death_solar_date" not in changes and any(k in changes for k in DEATH_FIELDS):
        changes["death_solar_date"] = None  # ngày dương cũ không còn đúng với ngày âm mới
    merged = {k: getattr(person, k) for k in ("is_deceased", *DEATH_FIELDS)} | changes
    changes.update(validate_death(merged))
    updated = (
        await session.execute(
            update(Person)
            .where(Person.id == person_id, Person.group_id == m.group_id, Person.version == version)
            .values(**changes, version=Person.version + 1, updated_at=utcnow())
            .returning(Person.id)
            .execution_options(synchronize_session=False)
        )
    ).first()
    if updated is None:
        await session.rollback()
        raise _conflict()
    record_audit(session, user.id, "person.update", "person", person_id, {"fields": sorted(changes)})
    await session.commit()
    await session.refresh(person)
    return person


@router.delete("/people/{person_id}", status_code=204)
async def delete_person(
    person_id: DbId,
    version: int = Depends(if_match),
    user: User = Depends(current_user),
    m: Membership = Depends(current_membership),
    session: AsyncSession = Depends(get_session),
):
    person = await _load(session, m.group_id, person_id)
    if person.version != version:
        raise _conflict()
    if (busy := await person_in_use(session, person_id)) is not None:
        raise AppError(busy, "Người này còn đang được dùng, không xoá được", 409)
    try:
        deleted = (
            await session.execute(
                delete(Person)
                .where(Person.id == person_id, Person.group_id == m.group_id, Person.version == version)
                .returning(Person.id)
            )
        ).first()
    except IntegrityError:  # lịch học mới được tạo sau lúc kiểm: FK ON DELETE RESTRICT chặn
        await session.rollback()
        raise AppError("person_has_schedules", "Người này còn thời khoá biểu, không xoá được", 409) from None
    if deleted is None:
        await session.rollback()
        raise _conflict()
    record_audit(session, user.id, "person.delete", "person", person_id, {"group_id": m.group_id})
    await session.commit()
    return Response(status_code=204)


@router.post("/relationships", status_code=201, response_model=RelationshipOut)
async def create_relationship(
    body: RelationshipIn,
    user: User = Depends(current_user),
    m: Membership = Depends(current_membership),
    session: AsyncSession = Depends(get_session),
):
    a, b, g = body.a_person_id, body.b_person_id, m.group_id
    if a == b:
        raise AppError("invalid_relationship", "Không thể tự có quan hệ với chính mình", 422)
    if body.kind == "spouse":
        a, b = sorted((a, b))
    # Khoá dòng group: tuần tự hoá mọi lần thêm quan hệ trong Nhà (kiểm vòng lặp + tối đa hai cha mẹ).
    await session.execute(select(Group.id).where(Group.id == g).with_for_update())
    found = (
        await session.execute(select(Person.id).where(Person.group_id == g, Person.id.in_((a, b))))
    ).scalars().all()
    if len(found) != 2:
        raise _not_found()
    exists = (
        await session.execute(
            select(Relationship.id).where(
                Relationship.kind == body.kind, Relationship.a_person_id == a, Relationship.b_person_id == b
            )
        )
    ).first()
    if exists:
        raise AppError("relationship_exists", "Quan hệ này đã có", 409)
    if body.kind == "parent_child":
        # a là cha/mẹ của b: lỗi nếu b đã là tổ tiên của a.
        if (await session.execute(_ANCESTOR_HIT, {"g": g, "start": a, "target": b})).first():
            raise AppError("relationship_cycle", "Quan hệ này tạo thành vòng lặp trong gia phả", 422)
        parents = (
            await session.execute(
                select(Relationship.id).where(Relationship.kind == "parent_child", Relationship.b_person_id == b)
            )
        ).all()
        if len(parents) >= 2:
            raise AppError("too_many_parents", "Một người chỉ có tối đa hai cha mẹ", 422)
    rel = Relationship(group_id=g, kind=body.kind, a_person_id=a, b_person_id=b)
    session.add(rel)
    try:
        await session.flush()
    except IntegrityError:
        await session.rollback()
        raise _not_found() from None
    record_audit(session, user.id, "relationship.create", "relationship", rel.id, {"kind": body.kind})
    await session.commit()
    return rel


@router.delete("/relationships/{relationship_id}", status_code=204)
async def delete_relationship(
    relationship_id: DbId,
    user: User = Depends(current_user),
    m: Membership = Depends(current_membership),
    session: AsyncSession = Depends(get_session),
):
    deleted = (
        await session.execute(
            delete(Relationship)
            .where(Relationship.id == relationship_id, Relationship.group_id == m.group_id)
            .returning(Relationship.id)
        )
    ).first()
    if deleted is None:
        raise _not_found()
    record_audit(session, user.id, "relationship.delete", "relationship", relationship_id, {})
    await session.commit()
    return Response(status_code=204)


@router.get("/family-tree", response_model=FamilyTreeOut)
async def family_tree(m: Membership = Depends(current_membership), session: AsyncSession = Depends(get_session)):
    people = (await session.execute(select(Person).where(Person.group_id == m.group_id).order_by(Person.id))).scalars()
    rels = (
        await session.execute(select(Relationship).where(Relationship.group_id == m.group_id).order_by(Relationship.id))
    ).scalars()
    return FamilyTreeOut(people=list(people), relationships=list(rels))
