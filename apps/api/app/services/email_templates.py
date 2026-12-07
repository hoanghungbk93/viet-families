"""Câu chữ email người dùng thấy. Mọi thư gom ở đây.

Không đưa mã vào tiêu đề: outbox chỉ xoá `body` sau khi gửi, `subject` được giữ lại."""

APP_NAME = "Gia Đình Việt"
OTP_MINUTES = 10


def verify_email(code: str) -> tuple[str, str]:
    subject = f"[{APP_NAME}] Mã xác minh email của bạn"
    body = (
        "Xin chào,\n\n"
        f"Mã xác minh email cho tài khoản {APP_NAME} của bạn là: {code}\n\n"
        f"Mã hết hạn sau {OTP_MINUTES} phút và chỉ dùng được một lần.\n"
        "Nếu bạn không đăng ký tài khoản, hãy bỏ qua thư này.\n\n"
        f"{APP_NAME}"
    )
    return subject, body


def reset_password(code: str) -> tuple[str, str]:
    subject = f"[{APP_NAME}] Mã đặt lại mật khẩu"
    body = (
        "Xin chào,\n\n"
        f"Mã đặt lại mật khẩu tài khoản {APP_NAME} của bạn là: {code}\n\n"
        f"Mã hết hạn sau {OTP_MINUTES} phút và chỉ dùng được một lần.\n"
        "Không đưa mã này cho bất kỳ ai. Nếu bạn không yêu cầu đặt lại mật khẩu, "
        "hãy bỏ qua thư này, mật khẩu của bạn vẫn giữ nguyên.\n\n"
        f"{APP_NAME}"
    )
    return subject, body
