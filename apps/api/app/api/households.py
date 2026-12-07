from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import DbId, current_membership, current_user, require_owner
from app.core.db import get_session
from app.core.errors import AppError
from app.core.ratelimit import hit, retry_after
from app.models import Group, Membership, User
from app.schemas.households import (
    HouseholdIn,
    HouseholdOut,
    InviteCreatedOut,
    InviteCreateIn,
    InviteOut,
    JoinIn,
    MemberOut,
)
from app.services import households as svc

router = APIRouter(prefix="/households", tags=["households"])


async def _household_out(session: AsyncSession, group_id: int, my_user_id: int) -> HouseholdOut:
    session.expire_all()
    group = await session.get(Group, group_id)
    rows = (
        await session.execute(
            select(Membership.user_id, User.display_name, Membership.role)
            .join(User, User.id == Membership.user_id)
            .where(Membership.group_id == group_id)
            .order_by(Membership.id)
        )
    ).all()
    members = [MemberOut(user_id=r[0], display_name=r[1], role=r[2]) for r in rows]
    my_role = next((m.role for m in members if m.user_id == my_user_id), None)
    if group is None or my_role is None:  # Nhà bị xoá hoặc người gọi bị mời ra song song
        raise svc._no_household()
    return HouseholdOut(id=group.id, name=group.name, my_role=my_role, members=members)


@router.post("", status_code=201, response_model=HouseholdOut)
async def create(body: HouseholdIn, user: User = Depends(current_user), session: AsyncSession = Depends(get_session)):
    group = await svc.create_household(session, user, body.name)
    return await _household_out(session, group.id, user.id)


@router.get("/me", response_model=HouseholdOut)
async def get_me(
    user: User = Depends(current_user),
    m: Membership = Depends(current_membership),
    session: AsyncSession = Depends(get_session),
):
    return await _household_out(session, m.group_id, user.id)


@router.patch("/me", response_model=HouseholdOut)
async def rename(
    body: HouseholdIn,
    user: User = Depends(current_user),
    _: Membership = Depends(require_owner),
    session: AsyncSession = Depends(get_session),
):
    group = await svc.rename(session, user, body.name)
    return await _household_out(session, group.id, user.id)


@router.delete("/me", status_code=204)
async def delete_me(
    user: User = Depends(current_user),
    _: Membership = Depends(require_owner),
    session: AsyncSession = Depends(get_session),
):
    await svc.delete_household(session, user)
    return Response(status_code=204)


@router.post("/me/invites", status_code=201, response_model=InviteCreatedOut)
async def create_invite(
    body: InviteCreateIn | None = None,
    user: User = Depends(current_user),
    _: Membership = Depends(require_owner),
    session: AsyncSession = Depends(get_session),
):
    invite, code = await svc.create_invite(session, user, (body or InviteCreateIn()).max_uses)
    return InviteCreatedOut(id=invite.id, code=code, expires_at=invite.expires_at, max_uses=invite.max_uses)


@router.get("/me/invites", response_model=list[InviteOut])
async def list_invites(m: Membership = Depends(require_owner), session: AsyncSession = Depends(get_session)):
    return [
        InviteOut(
            id=i.id, expires_at=i.expires_at, max_uses=i.max_uses, used_count=i.used_count, revoked_at=i.revoked_at
        )
        for i in await svc.list_invites(session, m.group_id)
    ]


@router.delete("/me/invites/{invite_id}", status_code=204)
async def revoke_invite(
    invite_id: DbId,
    user: User = Depends(current_user),
    _: Membership = Depends(require_owner),
    session: AsyncSession = Depends(get_session),
):
    await svc.revoke_invite(session, user, invite_id)
    return Response(status_code=204)


@router.post("/join", response_model=HouseholdOut)
async def join(body: JoinIn, user: User = Depends(current_user), session: AsyncSession = Depends(get_session)):
    key = f"rl:join:{user.id}"
    if not await hit(key, 10, 900, fail_closed=True):
        raise AppError(
            "rate_limited",
            "Bạn thử mã quá nhiều lần, hãy đợi một lúc",
            429,
            headers={"Retry-After": str(await retry_after(key))},
        )
    m = await svc.join_by_code(session, user, body.code)
    return await _household_out(session, m.group_id, user.id)


@router.post("/me/leave", status_code=204)
async def leave(
    confirm_delete: bool = Query(False),
    user: User = Depends(current_user),
    _: Membership = Depends(current_membership),
    session: AsyncSession = Depends(get_session),
):
    await svc.leave(session, user, confirm_delete)
    return Response(status_code=204)


@router.post("/me/members/{user_id}/transfer-owner", status_code=204)
async def transfer_owner(
    user_id: DbId, m: Membership = Depends(require_owner), session: AsyncSession = Depends(get_session)
):
    await svc.transfer_owner(session, m, user_id)
    return Response(status_code=204)


@router.delete("/me/members/{user_id}", status_code=204)
async def remove_member(
    user_id: DbId, m: Membership = Depends(require_owner), session: AsyncSession = Depends(get_session)
):
    await svc.remove_member(session, m, user_id)
    return Response(status_code=204)
