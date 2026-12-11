"""变更签收领域服务：字段、状态和动作来自业务配置，数据处理骨架由基类复用。"""
from __future__ import annotations

from app.services.base import BaseModuleService
from app.services.release import (
    PENDING_STATUS,
    SIGNED_STATUS,
    change_attribution,
    change_fields,
    matched_fields,
    normalize,
    now_iso,
    plan_fields,
    plan_version,
)


class ChangeService(BaseModuleService):
    MODULE = "change"
    ENTITY = "变更单"
    OPERATION_TERM = "签收变更"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "变更事项", "影响田块", "生效日期", "签收期限", "登记编号", "负责人", "生效版本",
        "签收版本", "签收田块", "签收计划", "核验结果", "消费发布", "消费计划", "消费回执",
        "消费版本", "备注说明",
    ]
    REQUIRED_FIELDS = ["变更事项", "影响田块", "生效日期"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"签收变更": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _signature_check(self, change: dict) -> tuple[bool, str, dict | None]:
        """核对这笔签收对应的版本和田块是否和计划一致。

        返回 (是否可签, 说明, 命中的计划)。同一田块只要存在季末计划，签收版本
        就必须与计划当前的发布版本一致，否则签收结果不能用于解锁发布。
        """
        from app.store import store

        fields = change_fields(change)
        if not fields:
            return False, f"变更单 {change.get('id')} 缺少影响田块，无法核对签收范围", None
        declared_version = normalize(change.get("生效版本"))
        if not declared_version:
            return False, f"变更单 {change.get('id')} 缺少生效版本，无法核对签收对应的发布版本", None

        plans = store.rows("seasonplan")
        covering = [
            plan for plan in plans
            if plan.get("status") != "已撤回" and matched_fields(plan_fields(plan), fields)
        ]
        # 同田同版本可能有历史计划：优先挑还没发布的（下次发布），其次最新的。
        ordered = sorted(
            covering,
            key=lambda plan: (
                0 if plan.get("status") == "待确认" else 1 if plan.get("status") == "已确认" else 2,
                -int(plan.get("id") or 0),
            ),
        )
        matched_plan = next(
            (plan for plan in ordered if _same(plan_version(plan), declared_version)), None
        )
        if matched_plan is not None:
            return True, f"签收版本 {declared_version} 与计划 {matched_plan.get('id')} 的发布版本一致", matched_plan

        if covering:
            conflict = covering[0]
            return False, (
                f"变更单 {change.get('id')} 的签收版本 {declared_version} 与计划 "
                f"{conflict.get('id')} 对应田块 {'、'.join(fields)} 的发布版本 "
                f"{plan_version(conflict) or '（空）'} 不一致，不能按版本 {declared_version} 签收"
            ), None

        # 没有同田块的计划时仍允许签收，只锁定版本；后续发布建好后按版本核对。
        return True, f"田块 {'、'.join(fields)} 暂无同版本计划，签收版本按 {declared_version} 锁定", None

    def _sign(self, change: dict) -> tuple[dict, str]:
        from app.store import store

        allowed, reason, plan = self._signature_check(change)
        if not allowed:
            return change, reason

        fields = change_fields(change)
        version = normalize(change.get("生效版本"))
        change["status"] = SIGNED_STATUS
        change["pending"] = False
        change["abnormal"] = False
        change["签收版本"] = version
        change["签收田块"] = "、".join(fields)
        change["签收计划"] = plan.get("id") if plan else None
        change["签收计划版本"] = plan_version(plan) if plan else ""
        change["签收时刻"] = now_iso()
        change["核验结果"] = (
            "版本和田块与计划发布一致" if plan is not None else "暂无同版本计划，待发布时复核"
        )

        changes = store.rows("change")
        if change.get("事项组") and sum(
            1 for row in changes if row.get("事项组") == change.get("事项组")
        ) > 1:
            change["事项去重"] = "同一事项组只保留一笔签收生效"

        pending_requests = []
        if plan is not None:
            pending_requests = [
                receipt.get("request_id")
                for receipt in store.publications(plan.get("id"))
                if receipt.get("status") == "阻塞"
            ]
        change["关联发布申请"] = pending_requests
        if pending_requests:
            return change, (
                f"变更单 {change.get('id')} 已签收（版本 {version}，田块 {'、'.join(fields)}），"
                f"发布申请 {'、'.join(pending_requests)} 可继续办理"
            )
        return change, (
            f"变更单 {change.get('id')} 已签收（版本 {version}，田块 {'、'.join(fields)}），"
            f"该签收属于下次发布的核验范围"
        )

    def _run_action(self, entry_id: int, action: str, context: dict | None = None):
        from app.store import store

        if action == "签收变更":
            with store.transaction("change"):
                change = store.find("change", entry_id)
                if change is None:
                    return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
                if change.get("消费发布"):
                    return None, (
                        f"变更单 {entry_id} 已被发布申请 {change.get('消费发布')} 正式消费，不能重复签收"
                    )
                if change.get("status") == "已撤回":
                    return None, f"变更单 {entry_id} 已撤回，不能签收"
                allowed, reason, _ = self._signature_check(change)
                if not allowed:
                    return None, reason
                _, message = self._sign(change)
                return change, message

        if action == "撤回记录":
            with store.transaction("change"):
                change = store.find("change", entry_id)
                if change is None:
                    return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
                if change.get("消费发布"):
                    return None, (
                        f"变更单 {entry_id} 已被发布申请 {change.get('消费发布')} 消费，不能撤回"
                    )
                change["status"] = "已撤回"
                change["pending"] = False
                change["abnormal"] = True
                return change, f"{self.ENTITY}已撤回"

        return super()._run_action(entry_id, action)

    # ---- 跨模块查询 ----

    def check_hold_plan(self) -> dict:
        """变更签收 → 种植计划 action_hold：按实际覆盖田块列出被阻塞的计划。"""
        from app.store import store

        changes = store.rows(self.MODULE)
        pending_changes = [c for c in changes if c.get("status") == PENDING_STATUS]
        plans = store.rows("seasonplan")
        blocked = []
        releasable = []
        pending_unscoped = []
        for plan in plans:
            version = plan_version(plan)
            coverage = plan_fields(plan)
            if not version:
                continue
            match = None
            for change in pending_changes:
                if _same(change.get("生效版本", ""), version) and matched_fields(
                    coverage, change_fields(change)
                ):
                    match = change
                    break
            record = {
                "plan_id": plan["id"],
                "version": version,
                "status": plan.get("status"),
                "covered_fields": coverage,
            }
            if match is not None:
                record["blocking_change_id"] = match.get("id")
                record["blocked_fields"] = matched_fields(coverage, change_fields(match))
                record["reason"] = (
                    f"版本 {version} 的田块 {'、'.join(record['blocked_fields'])} "
                    f"还有待签变更单 {match.get('id')}"
                )
                blocked.append(record)
            else:
                same_version = [
                    change.get("id")
                    for change in pending_changes
                    if _same(change.get("生效版本", ""), version)
                ]
                record["pending_changes_out_of_scope"] = same_version
                releasable.append(record)
        for change in pending_changes:
            affected = change_fields(change)
            covered = any(
                _same(change.get("生效版本", ""), plan_version(plan))
                and matched_fields(plan_fields(plan), affected)
                for plan in plans
            )
            if not covered:
                pending_unscoped.append(
                    {"id": change.get("id"), "影响田块": change.get("影响田块"),
                     "生效版本": change.get("生效版本")}
                )
        return {
            "ok": True,
            "pending_change_count": len(pending_changes),
            "blocked_plans": blocked,
            "blocked_count": len(blocked),
            "releasable_plans": releasable,
            "unscoped_pending_changes": pending_unscoped,
            "message": (
                "本季还有影响计划覆盖田块的待确认变更单，请先签收变更。"
                if blocked else "所有影响计划覆盖田块的变更已签收"
            ),
        }

    def verify_change(self, entry_id: int) -> dict:
        return change_attribution(entry_id)

    def signature_receipt(self, entry_id: int) -> dict:
        """变更核验回执：说明这笔签收属于哪次发布的核验范围。"""
        result = change_attribution(entry_id)
        if not result.get("ok"):
            return result
        attribution = result["attribution"]
        change = result["change"]
        if attribution["consumed"]:
            outcome = "已被本次发布消费" if attribution["verified"] else "消费归属核对不一致"
            next_step = "无需再办理，原发布回执已含该签收项"
        elif change["status"] == SIGNED_STATUS:
            outcome = "已签收，归下次发布核验" if attribution["next_release"] else "已签收待核对"
            next_step = "等待对应版本的下次发布核验消费"
        else:
            outcome = "尚未签收"
            next_step = "签收后再由发布核验范围"
        return {
            "ok": True,
            "change_id": entry_id,
            "receipt_no": result["release"]["receipt_no"] if result["release"] else None,
            "signature": result["signature"],
            "attribution": attribution,
            "waiting_releases": result["waiting_releases"],
            "outcome": outcome,
            "next_step": next_step,
            "message": result["message"],
        }


def _same(left: str, right: str) -> bool:
    return (
        bool(normalize(left))
        and bool(normalize(right))
        and normalize(left).casefold() == normalize(right).casefold()
    )
