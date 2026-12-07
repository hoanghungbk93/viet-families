import argparse
import asyncio
import getpass
import sys

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.core import security
from app.core.db import SessionLocal
from app.core.errors import AppError
from app.models import Role, User
from app.models.base import utcnow
from app.services.audit import record_audit


async def create_admin(email: str) -> str:
    """Tạo admin đã xác minh email, hoặc nâng user có sẵn lên admin (chỉ đổi vai trò, giữ mọi thứ khác). Trả thông báo."""
    email = security.normalize_email(email)
    async with SessionLocal() as session:
        existing = (await session.execute(select(User).where(func.lower(User.email) == email).with_for_update(key_share=True))).scalar_one_or_none()
        if existing is not None:
            existing.role = Role.admin.value
            record_audit(session, None, "user_promoted_admin", "user", existing.id, {"via": "cli"})
            locked = not existing.is_active
            await session.commit()
            msg = f"Đã nâng {email} lên quản trị viên."
            if locked:
                msg += " Cảnh báo: tài khoản này đang bị khoá, hãy mở khoá bằng tài khoản admin khác."
            return msg
        password = getpass.getpass("Mật khẩu: ")
        if getpass.getpass("Nhập lại mật khẩu: ") != password:
            raise AppError("password_mismatch", "Hai lần nhập mật khẩu không khớp", 400)
        security.check_password_policy(password)
        user = User(
            email=email,
            password_hash=await security.hash_password_async(password),
            display_name="Quản trị viên",
            role=Role.admin.value,
            email_verified_at=utcnow(),
        )
        session.add(user)
        try:
            await session.flush()
        except IntegrityError:  # có người tạo cùng email song song
            await session.rollback()
            raise AppError("email_taken", "Email này vừa được tạo ở nơi khác, hãy chạy lại lệnh", 409) from None
        record_audit(session, None, "user_promoted_admin", "user", user.id, {"via": "cli"})
        await session.commit()
        return f"Đã tạo quản trị viên {email}."


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="app.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("create-admin", help="Tạo quản trị viên hoặc nâng một tài khoản lên quản trị viên")
    p.add_argument("--email", required=True)
    args = parser.parse_args(argv)
    try:
        print(asyncio.run(create_admin(args.email)))
    except AppError as exc:
        print(f"Lỗi: {exc.message}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
