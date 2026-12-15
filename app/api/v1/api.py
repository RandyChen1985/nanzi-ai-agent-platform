from fastapi import APIRouter, Depends
from app.core.dependencies import require_api_key, verify_v1_api_access
from app.api.v1.endpoints import (
    audio,
    browser,
    chat,
    schema,
    users,
    tasks,
    chatbi,
    fs,
    fs_team,
    code_execution,
    embed,
    sandbox,
    share,
    file_share,
    event_ingest,
)

# API Key + `verify_v1_api_access`（`embed.public_router` 等单独挂在下方；`chatbi.public_router` 仅 sql/checkauth，默认端点内强制 Key）
v1_secured = APIRouter(dependencies=[Depends(require_api_key), Depends(verify_v1_api_access)])

v1_secured.include_router(chat.router, prefix="/chat", tags=["V1 智能体对话"])
v1_secured.include_router(audio.router, prefix="/audio", tags=["V1 语音转文字"])
v1_secured.include_router(users.router, prefix="/users", tags=["V1 用户服务"])
v1_secured.include_router(embed.router, prefix="/embed", tags=["V1 嵌入式组件"])
v1_secured.include_router(schema.router, tags=["V1 Schema服务"])  # Rename tag for clarity
v1_secured.include_router(tasks.router, prefix="/tasks", tags=["V1 定时任务"])
v1_secured.include_router(chatbi.router, prefix="/chatbi", tags=["V1 ChatBI"])
v1_secured.include_router(fs.router, prefix="/chat/fs", tags=["V1 文件系统浏览器"])
v1_secured.include_router(fs_team.router, prefix="/chat/fs", tags=["V1 团队共享空间"])
v1_secured.include_router(code_execution.router, prefix="/chat/code-executions", tags=["V1 代码执行"])
v1_secured.include_router(browser.router, prefix="/chat/browser", tags=["V1 服务端浏览器"])
v1_secured.include_router(sandbox.router, tags=["V1 沙箱管理"])  # sandbox.router 内已携 /admin 前缀

v1_router = APIRouter()
v1_router.include_router(v1_secured)
# 画布多文件 HTML 的目录级静态资源：iframe 处于 opaque origin，发不出 Cookie/头，
# 能力只能由签名 URL 承载。签发端点仍在 v1_secured 上（走完整 ACL），这里只挂 serve。
v1_router.include_router(fs.serve_router, prefix="/chat/fs", tags=["V1 文件系统浏览器"])
v1_router.include_router(browser.viewer_router, prefix="/chat/browser", tags=["V1 服务端浏览器查看器"])
v1_router.include_router(embed.public_router, prefix="/embed", tags=["V1 嵌入式组件"])
v1_router.include_router(chat.public_router, prefix="/chat", tags=["V1 智能体对话"])
v1_router.include_router(chatbi.public_router, prefix="/chatbi", tags=["V1 ChatBI"])
# 访客分享页免鉴权：`share.public_router` 自带「可选鉴权」，不能挂到 v1_secured
v1_router.include_router(share.public_router, prefix="/share", tags=["V1 会话分享"])
# 文件分享同样免鉴权：`file_share.public_router` 自带可选鉴权，下载走 FileResponse
v1_router.include_router(file_share.public_router, prefix="/share/file", tags=["V1 文件分享"])
# 企业事件 webhook：仅 HMAC 验签，不经 require_api_key
v1_router.include_router(event_ingest.router, prefix="/events", tags=["V1 企业事件"])
