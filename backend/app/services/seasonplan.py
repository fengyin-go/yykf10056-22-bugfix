"""季末计划领域服务：发布范围按实际覆盖田块核对，并留下变更核验回执。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.release import (
    fetch_receipt,
    plan_receipts,
    release_plan,
    split_codes,
)


class SeasonplanService(BaseModuleService):
    MODULE = "seasonplan"
    ENTITY = "季末计划"
    OPERATION_TERM = "发布计划"
    # 发布不再简单地按“同版本还有待确认变更”一刀切，改由 release.release_plan
    # 按计划实际覆盖田块核对，因此这里不再使用通用 ACTION_HOLD。
    ACTION_HOLD = None
    LIST_FIELDS = [
        "季度名称", "耕种方案", "植保方案", "收割方案", "覆盖田块", "登记编号", "负责人",
        "生效版本", "最近发布申请", "最近核验回执", "最近发布版本", "备注说明",
    ]
    REQUIRED_FIELDS = ["季度名称", "耕种方案", "植保方案"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"发布计划": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    # 发布由专门的核验流程落库，这些字段在发布成功时一并写入。
    ACTION_FIELDS = {
        "发布计划": ["最近发布申请", "最近核验回执", "最近发布版本"],
    }
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _create_entry(self, values: dict[str, Any]):
        entry, missing = super()._create_entry(values)
        if entry is None:
            return entry, missing
        # 兼容把覆盖范围登记在“适用田块/田块编号”里的旧写法，统一落到覆盖田块。
        if not entry.get("覆盖田块"):
            for alias in ("适用田块", "覆盖田块编号", "田块编号"):
                if values.get(alias):
                    entry["覆盖田块"] = values.get(alias)
                    break
        return entry, missing

    def run_action(
        self, entry_id: int, action: str, context: dict[str, Any] | None = None
    ):
        context = context or {}
        if action == "发布计划":
            return self.publish(entry_id, context)
        return super().run_action(entry_id, action, context)

    def publish(self, entry_id: int, context: dict[str, Any] | None = None):
        context = context or {}
        request_id = (
            context.get("request_id")
            or context.get("发布申请")
            or context.get("申请号")
        )
        operator = context.get("operator") or context.get("经办人")
        result = release_plan(entry_id, request_id=request_id, operator=operator)
        return result.get("entry"), result["message"]

    def release(self, entry_id: int, request_id: str | None = None,
                operator: str | None = None) -> dict:
        """供跨模块路由直接调用，返回完整回执而不是只返回 {ok, message}。"""
        return release_plan(entry_id, request_id=request_id, operator=operator)

    def receipt(self, request_id: str) -> dict:
        return fetch_receipt(request_id)

    def release_continue(self, request_id: str, operator: str | None = None) -> dict:
        from app.services.release import continue_release
        return continue_release(request_id, operator=operator)

    def receipts(self, plan_id: int) -> dict:
        return plan_receipts(plan_id)

    def covered_fields(self, plan: dict[str, Any]) -> list[str]:
        return split_codes(plan.get("覆盖田块"))
