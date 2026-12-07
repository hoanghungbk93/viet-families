from fastapi import APIRouter, Depends, Header, Query, Response
from sqlalchemy import func, select, tuple_, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import DbId, current_membership, current_user, if_match
from app.core.db import get_session
from app.core.errors import AppError
from app.models import Expense, ExpenseCategory, Membership, User
from app.models.base import utcnow
from app.schemas.expenses import (
    CategoryIn,
    CategoryOut,
    CategoryPatch,
    CategoryTotal,
    ExpenseIn,
    ExpenseOut,
    ExpensePage,
    ExpensePatch,
    PayerTotal,
    SummaryOut,
    check_idempotency_key,
    decode_cursor,
    encode_cursor,
    month_range,
    request_hash,
)
from app.services.audit import record_audit

router = APIRouter(tags=["expenses"])

LEFT_NAME = "Thành viên đã rời"


def _not_found() -> AppError:
    return AppError("not_found", "Không tìm thấy", 404)


def _raise_if_fk(exc: IntegrityError) -> None:
    """Vi phạm khoá ngoại (23503) -> 404; mọi lỗi ràng buộc khác là lỗi thật, ném lại."""
    if getattr(exc.orig, "sqlstate", None) == "23503":
        raise _not_found() from None
    raise exc


def _conflict() -> AppError:
    return AppError("version_conflict", "Người khác vừa sửa, hãy tải lại", 409)


# ---------- Danh mục (mọi thành viên đều được thêm, sửa, xoá) ----------


async def _load_category(session: AsyncSession, group_id: int, category_id: int) -> ExpenseCategory:
    c = (
        await session.execute(
            select(ExpenseCategory).where(ExpenseCategory.id == category_id, ExpenseCategory.group_id == group_id)
        )
    ).scalar_one_or_none()
    if c is None:
        raise _not_found()
    return c


@router.get("/expense-categories", response_model=list[CategoryOut])
async def list_categories(m: Membership = Depends(current_membership), session: AsyncSession = Depends(get_session)):
    q = select(ExpenseCategory).where(ExpenseCategory.group_id == m.group_id).order_by(ExpenseCategory.sort, ExpenseCategory.id)
    return list((await session.execute(q)).scalars())


@router.post("/expense-categories", status_code=201, response_model=CategoryOut)
async def create_category(
    body: CategoryIn,
    user: User = Depends(current_user),
    m: Membership = Depends(current_membership),
    session: AsyncSession = Depends(get_session),
):
    c = ExpenseCategory(group_id=m.group_id, **body.model_dump())
    session.add(c)
    await session.flush()
    record_audit(session, user.id, "expense_category.create", "expense_category", c.id, {"group_id": m.group_id})
    await session.commit()
    return c


@router.patch("/expense-categories/{category_id}", response_model=CategoryOut)
async def patch_category(
    category_id: DbId,
    body: CategoryPatch,
    user: User = Depends(current_user),
    m: Membership = Depends(current_membership),
    session: AsyncSession = Depends(get_session),
):
    c = await _load_category(session, m.group_id, category_id)
    changes = body.model_dump(exclude_unset=True)
    if changes:
        for k, v in changes.items():
            setattr(c, k, v)
        record_audit(session, user.id, "expense_category.update", "expense_category", c.id, {"fields": sorted(changes)})
        await session.commit()
    return c


@router.delete("/expense-categories/{category_id}", status_code=204)
async def delete_category(
    category_id: DbId,
    user: User = Depends(current_user),
    m: Membership = Depends(current_membership),
    session: AsyncSession = Depends(get_session),
):
    c = await _load_category(session, m.group_id, category_id)
    in_use = AppError("category_in_use", "Danh mục đang có khoản chi, không xoá được", 409)
    # Kể cả khoản đã xoá mềm: dòng vẫn còn nên FK RESTRICT vẫn chặn.
    if (await session.execute(select(Expense.id).where(Expense.category_id == c.id).limit(1))).first():
        raise in_use
    try:
        await session.delete(c)
        record_audit(session, user.id, "expense_category.delete", "expense_category", category_id, {"group_id": m.group_id})
        await session.commit()
    except IntegrityError:  # khoản chi được tạo sau lúc kiểm
        await session.rollback()
        raise in_use from None
    return Response(status_code=204)


# ---------- Khoản chi ----------


async def _check_refs(session: AsyncSession, group_id: int, category_id: int | None, payer_id: int | None) -> None:
    """Danh mục phải thuộc Nhà (404, như people); người chi phải đang là thành viên (422)."""
    if category_id is not None:
        await _load_category(session, group_id, category_id)
    if payer_id is not None:
        ok = (
            await session.execute(
                select(Membership.id).where(Membership.group_id == group_id, Membership.user_id == payer_id)
            )
        ).first()
        if ok is None:
            raise AppError("payer_not_member", "Người chi không phải thành viên của Nhà", 422)


async def _load_expense(session: AsyncSession, group_id: int, expense_id: int) -> Expense:
    e = (
        await session.execute(
            select(Expense).where(Expense.id == expense_id, Expense.group_id == group_id, Expense.deleted_at.is_(None))
        )
    ).scalar_one_or_none()
    if e is None:
        raise _not_found()
    return e


async def _existing(session: AsyncSession, group_id: int, user_id: int, key: str) -> Expense | None:
    return (
        await session.execute(
            select(Expense).where(
                Expense.group_id == group_id, Expense.created_by == user_id, Expense.idempotency_key == key
            )
        )
    ).scalar_one_or_none()


def _replay(row: Expense, digest: str, response: Response) -> Expense:
    if row.request_hash != digest:
        raise AppError("idempotency_conflict", "Idempotency-Key này đã dùng cho nội dung khác", 409)
    response.status_code = 200  # trả đúng dòng đã lưu, kể cả khi sau đó nó bị xoá mềm
    return row


@router.post("/expenses", status_code=201, response_model=ExpenseOut)
async def create_expense(
    body: ExpenseIn,
    response: Response,
    idempotency_key: str | None = Header(default=None),
    user: User = Depends(current_user),
    m: Membership = Depends(current_membership),
    session: AsyncSession = Depends(get_session),
):
    key = check_idempotency_key(idempotency_key)
    digest = request_hash(body)
    gid, uid = m.group_id, user.id  # đọc trước: rollback làm hết hạn các object ORM
    if (row := await _existing(session, gid, uid, key)) is not None:
        return _replay(row, digest, response)
    payer = body.paid_by_user_id or uid
    await _check_refs(session, gid, body.category_id, body.paid_by_user_id)
    values = body.model_dump() | {"paid_by_user_id": payer}
    stmt = (
        pg_insert(Expense)
        .values(
            group_id=gid,
            created_by=uid,
            idempotency_key=key,
            request_hash=digest,
            version=1,
            created_at=utcnow(),
            updated_at=utcnow(),
            **values,
        )
        .on_conflict_do_nothing(index_elements=["group_id", "created_by", "idempotency_key"])
        .returning(Expense.id)
    )
    try:
        new_id = (await session.execute(stmt)).scalar_one_or_none()
    except IntegrityError as exc:  # danh mục bị xoá giữa lúc kiểm và lúc ghi
        await session.rollback()
        _raise_if_fk(exc)
    if new_id is None:  # request song song cùng key đã ghi trước: đọc dòng đó và so nội dung
        await session.rollback()
        row = await _existing(session, gid, uid, key)
        if row is None:  # không thể xảy ra (dòng không bị xoá cứng)
            raise AppError("internal_error", "Lỗi hệ thống", 500)
        return _replay(row, digest, response)
    record_audit(session, uid, "expense.create", "expense", new_id, {"group_id": gid, "amount_vnd": body.amount_vnd})
    await session.commit()
    return (await session.execute(select(Expense).where(Expense.id == new_id))).scalar_one()


@router.get("/expenses/summary", response_model=SummaryOut)
async def summary(
    month: str = Query(...),
    m: Membership = Depends(current_membership),
    session: AsyncSession = Depends(get_session),
):
    start, end = month_range(month)
    live = (
        Expense.group_id == m.group_id,
        Expense.deleted_at.is_(None),
        Expense.spent_on >= start,
        Expense.spent_on < end,
    )
    total = func.sum(Expense.amount_vnd)  # luôn tính lúc đọc, không lưu tổng
    cats = (
        await session.execute(
            select(Expense.category_id, ExpenseCategory.name, total)
            .join(ExpenseCategory, ExpenseCategory.id == Expense.category_id)
            .where(*live)
            .group_by(Expense.category_id, ExpenseCategory.name)
            .order_by(total.desc(), Expense.category_id)
        )
    ).all()
    # Chỉ người đang là thành viên mới có Membership.user_id; còn lại (đã rời, tài khoản đã xoá) gộp thành một dòng.
    payers = (
        await session.execute(
            select(Membership.user_id, User.display_name, total)
            .select_from(Expense)
            .outerjoin(
                Membership,
                (Membership.user_id == Expense.paid_by_user_id) & (Membership.group_id == Expense.group_id),
            )
            .outerjoin(User, User.id == Membership.user_id)
            .where(*live)
            .group_by(Membership.user_id, User.display_name)
            .order_by(total.desc(), Membership.user_id)
        )
    ).all()
    return SummaryOut(
        total=sum(int(r[2]) for r in cats),
        by_category=[CategoryTotal(category_id=c, name=n, total=int(t)) for c, n, t in cats],
        by_payer=[PayerTotal(user_id=u, display_name=n if u is not None else LEFT_NAME, total=int(t)) for u, n, t in payers],
    )


@router.get("/expenses", response_model=ExpensePage)
async def list_expenses(
    month: str | None = Query(None),
    category_id: int | None = Query(None, ge=1, le=2**63 - 1),
    cursor: str | None = Query(None, max_length=64),
    limit: int = Query(50, ge=1, le=100),
    m: Membership = Depends(current_membership),
    session: AsyncSession = Depends(get_session),
):
    q = select(Expense).where(Expense.group_id == m.group_id, Expense.deleted_at.is_(None))
    if month is not None:
        start, end = month_range(month)
        q = q.where(Expense.spent_on >= start, Expense.spent_on < end)
    if category_id is not None:
        q = q.where(Expense.category_id == category_id)
    if cursor is not None:
        c_date, c_id = decode_cursor(cursor)
        q = q.where(tuple_(Expense.spent_on, Expense.id) < tuple_(c_date, c_id))
    rows = list((await session.execute(q.order_by(Expense.spent_on.desc(), Expense.id.desc()).limit(limit + 1))).scalars())
    more = len(rows) > limit
    rows = rows[:limit]
    return ExpensePage(items=rows, next_cursor=encode_cursor(rows[-1].spent_on, rows[-1].id) if more else None)


@router.patch("/expenses/{expense_id}", response_model=ExpenseOut)
async def patch_expense(
    expense_id: DbId,
    body: ExpensePatch,
    version: int = Depends(if_match),
    user: User = Depends(current_user),
    m: Membership = Depends(current_membership),
    session: AsyncSession = Depends(get_session),
):
    e = await _load_expense(session, m.group_id, expense_id)
    if e.version != version:
        raise _conflict()
    changes = body.model_dump(exclude_unset=True)
    if not changes:
        return e
    await _check_refs(session, m.group_id, changes.get("category_id"), changes.get("paid_by_user_id"))
    try:
        updated = (
            await session.execute(
                update(Expense)
                .where(
                    Expense.id == expense_id,
                    Expense.group_id == m.group_id,
                    Expense.version == version,
                    Expense.deleted_at.is_(None),
                )
                .values(**changes, version=Expense.version + 1, updated_at=utcnow())
                .returning(Expense.id)
                .execution_options(synchronize_session=False)
            )
        ).first()
    except IntegrityError as exc:
        await session.rollback()
        _raise_if_fk(exc)
    if updated is None:
        await session.rollback()
        raise _conflict()
    record_audit(session, user.id, "expense.update", "expense", expense_id, {"fields": sorted(changes)})
    await session.commit()
    await session.refresh(e)
    return e


@router.delete("/expenses/{expense_id}", status_code=204)
async def delete_expense(
    expense_id: DbId,
    version: int = Depends(if_match),
    user: User = Depends(current_user),
    m: Membership = Depends(current_membership),
    session: AsyncSession = Depends(get_session),
):
    e = await _load_expense(session, m.group_id, expense_id)
    if e.version != version:
        raise _conflict()
    now = utcnow()
    done = (
        await session.execute(
            update(Expense)
            .where(
                Expense.id == expense_id,
                Expense.group_id == m.group_id,
                Expense.version == version,
                Expense.deleted_at.is_(None),
            )
            .values(deleted_at=now, version=Expense.version + 1, updated_at=now)
            .returning(Expense.id)
        )
    ).first()
    if done is None:
        await session.rollback()
        raise _conflict()
    record_audit(session, user.id, "expense.delete", "expense", expense_id, {"group_id": m.group_id})
    await session.commit()
    return Response(status_code=204)
