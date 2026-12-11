"""季末计划发布与变更核验回执。

发布是否成立只取决于“计划当前发布版本 + 计划实际覆盖的田块”：
- 只有同版本、且影响计划覆盖田块的待签变更才会阻塞发布；
- 只有同版本、影响覆盖田块且已经签收的变更才会被本次发布消费；
- 同一笔签收只能被一次发布消费，消费后由回执和变更单双向留痕。

发布申请以 request_id 作为幂等凭据：响应丢失后用同一个申请号可以取回
原核验结果；原申请停在未签时，签收后再用同一个申请号继续办理。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.store import store

PENDING_STATUS = "待确认"
SIGNED_STATUS = "已确认"
BLOCKED_STATUS = "阻塞"
RELEASED_STATUS = "已生效"

PLAN_FIELD_KEYS = ("覆盖田块", "适用田块", "覆盖田块编号", "田块编号")
CHANGE_FIELD_KEYS = ("影响田块", "田块编号")
_SPLITTERS = ("，", ",", "、", ";", "；", "|", "/", "\n", "\r", "\t", " ")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def normalize(value: Any) -> str:
    return str(value or "").strip()


def token_key(value: Any) -> str:
    return normalize(value).casefold()


def split_codes(value: Any) -> list[str]:
    """把“QT-7、QT-8”/“QT-7,QT-8”/数组统一拆成田块编号列表。"""
    tokens: list[str] = []
    if isinstance(value, (list, tuple, set)):
        for item in value:
            tokens.extend(split_codes(item))
        return tokens
    text = normalize(value)
    for separator in _SPLITTERS:
        text = text.replace(separator, "\n")
    for part in text.split("\n"):
        part = part.strip()
        if part:
            tokens.append(part)
    return tokens


def unique_tokens(tokens: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for token in tokens:
        key = token_key(token)
        if key and key not in seen:
            seen.add(key)
            result.append(token)
    return result


def _first_field(record: dict[str, Any], keys: tuple[str, ...]) -> list[str]:
    """按业务字段优先级取第一个非空田块集合，避免多个别名互相混入。"""
    for key in keys:
        tokens = unique_tokens(split_codes(record.get(key)))
        if tokens:
            return tokens
    return []


def plan_fields(plan: dict[str, Any]) -> list[str]:
    return _first_field(plan, PLAN_FIELD_KEYS)


def change_fields(change: dict[str, Any]) -> list[str]:
    return _first_field(change, CHANGE_FIELD_KEYS)


def plan_version(plan: dict[str, Any]) -> str:
    return normalize(plan.get("生效版本"))


def change_version(change: dict[str, Any]) -> str:
    """签收结果以签收时锁定的版本为准，未锁定时退回变更单的生效版本。"""
    return normalize(change.get("签收版本") or change.get("生效版本"))


def matched_fields(coverage: list[str], affected: list[str]) -> list[str]:
    affected_keys = {token_key(token) for token in affected}
    return [token for token in coverage if token_key(token) in affected_keys]


def _same_version(left: str, right: str) -> bool:
    return bool(left) and bool(right) and left.casefold() == right.casefold()


def _change_brief(change: dict[str, Any], matched: list[str] | None = None) -> dict[str, Any]:
    return {
        "id": change.get("id"),
        "变更事项": change.get("变更事项"),
        "影响田块": change.get("影响田块"),
        "生效版本": change.get("生效版本"),
        "签收版本": change.get("签收版本"),
        "status": change.get("status"),
        "matched_fields": matched or [],
    }


def _blocking_reason(change: dict[str, Any], version: str, matched: list[str]) -> str:
    fields = "、".join(matched) or normalize(change.get("影响田块"))
    return f"发布版本 {version} 的田块 {fields} 上还有未签收变更单 {change.get('id')}"


def _out_of_scope_reason(change: dict[str, Any], version: str, coverage: list[str]) -> str:
    fields = "、".join(change_fields(change)) or "未登记田块"
    return (
        f"变更单 {change.get('id')}（版本 {change.get('生效版本') or '未登记'}，"
        f"田块 {fields}）不在发布版本 {version} 的覆盖范围 {'、'.join(coverage) or '（空）'} 内"
    )


def _next_receipt_no() -> str:
    existing = store.publications()
    numbers = []
    for item in existing:
        value = str(item.get("receipt_no", ""))
        if value.startswith("RV-") and value[3:].isdigit():
            numbers.append(int(value[3:]))
    return f"RV-{max(numbers, default=0) + 1:04d}"


def _append_attempt(receipt: dict[str, Any], status: str, blocking: list[dict], consumed: list[dict]) -> None:
    receipt.setdefault("attempts", []).append(
        {
            "attempt": len(receipt.get("attempts", [])) + 1,
            "status": status,
            "blocking_change_ids": [item["id"] for item in blocking],
            "consumed_change_ids": [item["id"] for item in consumed],
            "at": now_iso(),
        }
    )


def _message_for(receipt: dict[str, Any]) -> str:
    if receipt["status"] == RELEASED_STATUS:
        names = "、".join(str(item["id"]) for item in receipt["consumed_changes"])
        consumed = f"消费签收项 {names}" if names else "本次没有可消费的签收项"
        return f"计划 {receipt['plan_id']} 已按版本 {receipt['plan_version']} 发布，{consumed}，核验回执 {receipt['receipt_no']}"
    reasons = "；".join(item["reason"] for item in receipt["blocking_changes"])
    return f"计划 {receipt['plan_id']} 发布被阻塞（回执 {receipt['receipt_no']}）：{reasons}"


def _publication_result(
    receipt: dict[str, Any],
    *,
    entry: dict[str, Any] | None = None,
    ok: bool | None = None,
) -> dict[str, Any]:
    success = receipt["status"] == RELEASED_STATUS if ok is None else ok
    return {
        "ok": success,
        "message": _message_for(receipt),
        "receipt": receipt,
        "entry": entry,
    }


def _relevant(
    changes: list[dict[str, Any]],
    version: str,
    coverage: list[str],
) -> tuple[list[tuple[dict[str, Any], list[str]]], list[dict[str, Any]]]:
    """按“同版本 + 覆盖田块”筛出相关变更，其余同版本变更只做范围说明。"""
    relevant: list[tuple[dict[str, Any], list[str]]] = []
    out_of_scope: list[dict[str, Any]] = []
    for change in changes:
        if change.get("status") == "已撤回":
            continue
        version_matched = _same_version(change_version(change), version)
        overlap = matched_fields(coverage, change_fields(change))
        if version_matched and overlap:
            relevant.append((change, overlap))
        elif version_matched and not overlap:
            out_of_scope.append(change)
    return relevant, out_of_scope


def release_plan(
    plan_id: int,
    *,
    request_id: str | None = None,
    operator: str | None = None,
) -> dict[str, Any]:
    request_id = normalize(request_id)
    if not request_id:
        # 没有显式申请号时也给一个可回查的凭据，方便响应丢失后定位。
        request_id = f"PLAN-{plan_id}-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S%f')}"

    with store.transaction("seasonplan", "change"):
        plan = next((row for row in store.rows("seasonplan") if row.get("id") == plan_id), None)
        if plan is None:
            return {"ok": False, "message": f"季末计划 {plan_id} 不存在或已归档", "receipt": None}

        existing = store.publication(request_id)
        if existing and existing.get("plan_id") != plan_id:
            return {
                "ok": False,
                "message": f"发布申请 {request_id} 已用于计划 {existing.get('plan_id')}，不能改用于计划 {plan_id}",
                "receipt": existing,
                "entry": store.find("seasonplan", existing.get("plan_id")),
            }

        # 已生效的发布是不可重算的：响应丢失后原申请必须拿回同一份核验结果。
        if existing and existing.get("status") == RELEASED_STATUS:
            return _publication_result(existing, entry=plan)

        if existing:
            # 阻塞中的原申请继续办理：版本和覆盖范围沿用第一次核验的快照，
            # 这样同一申请号前后的归属不会漂移。
            version = existing["plan_version"]
            coverage = list(existing["covered_fields"])
            receipt = existing
        else:
            version = plan_version(plan)
            coverage = plan_fields(plan)
            if not version:
                return {
                    "ok": False,
                    "message": f"季末计划 {plan_id} 缺少发布版本（生效版本），无法核对发布范围",
                    "receipt": None,
                }
            receipt = {
                "request_id": request_id,
                "receipt_no": _next_receipt_no(),
                "plan_id": plan_id,
                "plan_version": version,
                "covered_fields": coverage,
                "scope_declared": bool(coverage),
                "status": BLOCKED_STATUS,
                "consumed_changes": [],
                "blocking_changes": [],
                "out_of_scope_changes": [],
                "already_consumed_changes": [],
                "operator": operator or "",
                "created_at": now_iso(),
                "updated_at": now_iso(),
                "attempts": [],
            }

        changes = store.rows("change")
        relevant, out_of_scope = _relevant(changes, version, coverage)

        blocking_changes: list[dict[str, Any]] = []
        consumable: list[tuple[dict[str, Any], list[str]]] = []
        already_consumed: list[dict[str, Any]] = []
        for change, overlap in relevant:
            if change.get("status") == PENDING_STATUS:
                brief = _change_brief(change, overlap)
                brief["reason"] = _blocking_reason(change, version, overlap)
                blocking_changes.append(brief)
            elif change.get("status") == SIGNED_STATUS:
                if change.get("消费发布"):
                    brief = _change_brief(change, overlap)
                    brief["consumed_by_request_id"] = change.get("消费发布")
                    already_consumed.append(brief)
                else:
                    consumable.append((change, overlap))

        # 每笔已签变更都是独立签收项，按自己的签收凭据核销；已消费过的不会
        # 进入 consumable，因此同一笔签收不会被下一次发布再消费一次。
        receipt["blocking_changes"] = blocking_changes
        receipt["out_of_scope_changes"] = [
            {
                **_change_brief(change),
                "reason": _out_of_scope_reason(change, version, coverage),
            }
            for change in out_of_scope
        ]
        receipt["already_consumed_changes"] = already_consumed
        receipt["updated_at"] = now_iso()
        receipt["operator"] = operator or receipt.get("operator", "")

        if blocking_changes:
            receipt["status"] = BLOCKED_STATUS
            receipt["consumed_changes"] = []
            _append_attempt(receipt, BLOCKED_STATUS, blocking_changes, [])
            store.save_publication(receipt)
            return _publication_result(receipt, entry=plan, ok=False)

        consumed: list[dict[str, Any]] = []
        for change, overlap in consumable:
            change["签收版本"] = change.get("签收版本") or change_version(change)
            change["消费发布"] = request_id
            change["消费计划"] = plan_id
            change["消费回执"] = receipt["receipt_no"]
            change["消费版本"] = version
            brief = _change_brief(change, overlap)
            brief["consumed_by_request_id"] = request_id
            consumed.append(brief)

        plan["status"] = "已确认"
        plan["pending"] = False
        plan["abnormal"] = False
        plan["最近发布申请"] = request_id
        plan["最近核验回执"] = receipt["receipt_no"]
        plan["最近发布版本"] = version

        receipt["status"] = RELEASED_STATUS
        receipt["consumed_changes"] = consumed
        receipt["blocking_changes"] = []
        receipt["updated_at"] = now_iso()
        _append_attempt(receipt, RELEASED_STATUS, [], consumed)
        store.save_publication(receipt)
        return _publication_result(receipt, entry=plan)


def fetch_receipt(request_id: str) -> dict[str, Any]:
    receipt = store.publication(normalize(request_id))
    if receipt is None:
        return {
            "ok": False,
            "message": f"没有找到发布申请 {request_id} 的核验回执",
            "receipt": None,
        }
    return {
        "ok": True,
        "message": _message_for(receipt),
        "receipt": receipt,
        "entry": store.find("seasonplan", receipt.get("plan_id")),
    }


def continue_release(request_id: str, *, operator: str | None = None) -> dict[str, Any]:
    receipt = store.publication(normalize(request_id))
    if receipt is None:
        return {
            "ok": False,
            "message": f"没有找到发布申请 {request_id}，无法继续原发布",
            "receipt": None,
        }
    return release_plan(receipt["plan_id"], request_id=request_id, operator=operator)


def plan_receipts(plan_id: int) -> dict[str, Any]:
    receipts = store.publications(plan_id)
    return {
        "ok": True,
        "plan_id": plan_id,
        "count": len(receipts),
        "items": receipts,
        "message": f"计划 {plan_id} 共 {len(receipts)} 份发布核验回执",
    }


def change_attribution(change_id: int) -> dict[str, Any]:
    """用签收记录和发布凭据双向核对一次变更签收的真实归属。"""
    change = store.find("change", change_id)
    if change is None:
        return {"ok": False, "message": f"变更单 {change_id} 不存在或已归档"}

    fields = change_fields(change)
    version = change_version(change)
    request_id = normalize(change.get("消费发布"))
    release = store.publication(request_id) if request_id else None
    in_receipt = bool(
        release
        and any(item.get("id") == change_id for item in release.get("consumed_changes", []))
    )

    waiting: list[dict[str, Any]] = []
    for receipt in store.publications():
        if receipt.get("status") != BLOCKED_STATUS:
            continue
        plan = store.find("seasonplan", receipt.get("plan_id"))
        if plan is None:
            continue
        if not _same_version(receipt.get("plan_version", ""), version):
            continue
        if not matched_fields(receipt.get("covered_fields", []), fields):
            continue
        waiting.append(
            {
                "request_id": receipt.get("request_id"),
                "receipt_no": receipt.get("receipt_no"),
                "plan_id": receipt.get("plan_id"),
                "plan_version": receipt.get("plan_version"),
                "blocking_change_ids": [
                    item.get("id") for item in receipt.get("blocking_changes", [])
                ],
            }
        )

    consumed = bool(request_id)
    consistent = True
    if consumed:
        consistent = bool(
            release
            and release.get("status") == RELEASED_STATUS
            and in_receipt
            and release.get("plan_id") == change.get("消费计划")
            and _same_version(release.get("plan_version", ""), version)
        )
    elif change.get("status") == SIGNED_STATUS:
        consistent = release is None

    if consumed:
        message = (
            f"变更单 {change_id} 已被发布申请 {request_id}（回执 {change.get('消费回执')}）"
            f"按版本 {change.get('消费版本')} 正式消费，本次归属{'核对一致' if consistent else '核对不一致'}"
        )
    elif change.get("status") == SIGNED_STATUS:
        message = (
            f"变更单 {change_id}（版本 {normalize(change.get('生效版本'))}，"
            f"田块 {'、'.join(fields) or '未登记'}）已签收但尚未被任何发布消费，属于下次发布"
        )
    else:
        message = (
            f"变更单 {change_id}（版本 {normalize(change.get('生效版本'))}，"
            f"田块 {'、'.join(fields) or '未登记'}）尚未签收"
        )

    return {
        "ok": True,
        "message": message,
        "change": _change_brief(change, fields),
        "signature": {
            "status": change.get("status"),
            "签收版本": change.get("签收版本"),
            "签收田块": change.get("签收田块"),
            "签收计划": change.get("签收计划"),
            "核验结果": change.get("核验结果"),
        },
        "attribution": {
            "consumed": consumed,
            "release_request_id": request_id or None,
            "receipt_no": change.get("消费回执"),
            "plan_id": change.get("消费计划"),
            "plan_version": change.get("消费版本"),
            "in_release_receipt": in_receipt,
            "verified": consistent,
            "next_release": not consumed,
        },
        "release": release,
        "waiting_releases": waiting,
    }
