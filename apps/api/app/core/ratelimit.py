import ipaddress

from fastapi import Request

from app.core.config import settings


def _trusted(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    for proxy in settings.trusted_proxies:
        try:
            if addr in ipaddress.ip_network(proxy, strict=False):
                return True
        except ValueError:
            continue
    return False


def client_ip(request: Request) -> str:
    """IP của client. Chỉ tin X-Forwarded-For khi peer là proxy đã khai trong `trusted_proxies`;
    khi đó lấy địa chỉ ngoài cùng bên phải không thuộc proxy tin cậy."""
    peer = request.client.host if request.client else "unknown"
    if not _trusted(peer):
        return peer
    hops = [h.strip() for h in request.headers.get("x-forwarded-for", "").split(",") if h.strip()]
    for hop in reversed(hops):
        if not _trusted(hop):
            return hop
    return peer
