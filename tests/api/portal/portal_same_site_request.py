"""门户同源校验单测辅助：直连端点协程时须带上合法 Origin。"""

from types import SimpleNamespace

DEFAULT_PORTAL_NETLOC = "localhost:8001"


def portal_http_request(*, origin: str | None = f"http://{DEFAULT_PORTAL_NETLOC}", referer: str | None = None):
    headers: dict[str, str] = {}
    if origin is not None:
        headers["origin"] = origin
    if referer is not None:
        headers["referer"] = referer
    request = SimpleNamespace(headers=headers)
    request.url = SimpleNamespace(scheme="http")
    return request