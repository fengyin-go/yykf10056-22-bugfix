"""业务路由汇总：所有模块共用一套资源路由，由领域服务完成分派。

固定路径的跨模块路由必须排在 `/api/{module}/{entry_id}` 之前注册，
否则 `/api/business/change-hold-plan` 会被动态路由当成 entry_id 解析并报 422。
"""
from __future__ import annotations

from app.routers import business, resource

ROUTERS = [business, resource]
