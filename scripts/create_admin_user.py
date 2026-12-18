"""
单独创建管理员用户的脚本
功能：
1. 连接数据库
2. 创建管理员账号（使用新的加密机制）
"""
import asyncio
import sys
import os

# 添加项目路径
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


async def create_admin_user():
    """创建管理员账号（使用新的加密机制）"""
    print("=" * 60)
    print("创建管理员账号")
    print("=" * 60)
    
    # 先在导入 app.core.orm（导入即建 engine）之前校验连接配置并给出中文提示；
    # 数据库类型由 db-prod / db-prod-pg 的 wrapper 导出，连接参数取 .env / 环境变量。
    from scripts._admin_db_bootstrap import ensure_database_config

    ensure_database_config()

    from app.core import database
    from app.services.auth_service import AuthService
    from app.core.orm import AsyncSessionLocal
    from sqlalchemy import select
    from app.models.user import User
    # Register the association table before SQLAlchemy configures User.roles.
    from app.models.permission import UserRoleRelation  # noqa: F401

    try:
        await database.init_db()
        
        # 检查是否已存在管理员
        async with AsyncSessionLocal() as session:
            admin = (
                await session.execute(select(User).where(User.user_name == "admin"))
            ).scalar_one_or_none()
            if admin:
                if admin.role != "admin":
                    raise RuntimeError(
                        "User 'admin' already exists but is not an admin; refusing to elevate it."
                    )
                print("⚠️  管理员账号已存在，跳过创建")
                print()
                print("提示：如需重置，请先手动删除：")
                print("  DELETE FROM ai_agent_users WHERE user_name = 'admin';")
                return
        
        # 创建管理员（自动使用新的加密机制）
        print("正在创建管理员账号...")
        api_key = await AuthService.generate_api_key(
            user_name="admin",
            role="admin",
            remark="系统管理员"
        )
        
        print()
        print("✅ 管理员账号创建成功！")
        print()
        print("=" * 60)
        print("🔑 管理员 API Key（请立即保存）")
        print("=" * 60)
        print()
        print(f"   用户名: admin")
        print(f"   API Key: {api_key}")
        print()
        print("⚠️  重要提示：")
        print("   - 此 API Key 仅显示一次，请立即保存")
        print("   - 使用此 Key 登录前端或访问管理接口")
        print()
        
    except Exception as e:
        print(f"❌ 创建管理员失败: {e}")
        import traceback
        traceback.print_exc()
        raise
    finally:
        await database.close_db()


if __name__ == "__main__":
    asyncio.run(create_admin_user())
