from __future__ import annotations

import re
from copy import deepcopy
from datetime import datetime, timezone
from typing import Any

from . import workbench_agent_capability_registry as capability_registry
from . import workbench_agent_state as agent_state
from . import workbench_state_reducer as state_reducer
from . import workbench_context_switch as context_switch
from . import workbench_dry_run
from . import workbench_intent_router as intent_router
from . import workbench_skill_selector as skill_selector
from . import workbench_task_object_memory as task_object_memory
from . import workbench_teacher_input_analysis as teacher_input_analysis


RUNTIME_VERSION = "064C_agent_runtime_min_loop_v1"
RUNTIME_MODE = "workbench_agent_runtime_dry_run"
ALLOWED_RUNTIME_ACTIONS = {
    "generate_unit_brief_candidate",
    "generate_semester_plan_candidate",
    "generate_lesson_brief_candidate",
    "start_official_field_question_flow",
    "refine_activity_candidate",
    "generate_task_sheet_candidate",
    "start_semester_schedule_planning",
    "open_resource_cards",
    "open_package_check",
    "ask_teacher_for_missing_slots",
    "show_course_catalog_if_available",
    "ask_teacher_to_choose_topic",
    "ask_for_textbook_or_grade_plan",
    "acknowledge_feedback_and_explain",
    "revise_current_candidate_using_teacher_content",
    "no_generation_reply_only",
    "apply_last_candidate_to_preview",
    "answer_from_current_context",
    "ask_clarifying_question",
    "update_context_only",
    "reject_last_candidate",
    "modify_last_candidate",
    "answer_official_field",
    "skip_official_field_with_fallback",
    "open_package_preview",
    "open_export_gate",
    "create_export_record_preview",
    "reply_only",
    "update_task_object_memory",
    "split_lesson_components",
    "ask_which_field_to_edit",
}
FORBIDDEN_ACTIONS = {
    "write_database",
    "feishu_write",
    "formal_scoring",
    "classroom_app_connect",
    "student_submit_create",
    "real_export",
    "shell_execute",
    "file_write",
    "free_tool_execution",
    "arbitrary_file_access",
}
FALSE_SAFETY_FLAGS = {
    "database_write_allowed": False,
    "direct_write_allowed": False,
    "overwrite_content_allowed": False,
    "feishu_write_allowed": False,
    "formal_scoring_allowed": False,
    "classroom_app_connect_allowed": False,
    "student_submit_allowed": False,
    "student_submit_connect_allowed": False,
    "real_export_allowed": False,
    "real_download_allowed": False,
    "teacher_review_required": True,
}
RESPONSE_SAFETY = {
    "candidate_only": True,
    "teacher_review_required": True,
    "direct_write": False,
    "overwrite_content": False,
    "locked_cards_modified": False,
    "feishu_write_allowed": False,
    "formal_scoring_allowed": False,
    "classroom_app_connect_allowed": False,
    "student_submit_connect_allowed": False,
    "real_download_allowed": False,
}


def run_runtime_dry_run(payload: Any) -> tuple[dict[str, Any], int]:
    request = payload if isinstance(payload, dict) else {}
    teacher_message = str(request.get("teacher_message") or "").strip()
    runtime_state = agent_state.build_runtime_state(request)
    observed_state = agent_state.observe_state(request)
    session_integrity = _session_integrity_check(request, runtime_state)
    if session_integrity.get("warnings"):
        runtime_state["session_integrity"] = deepcopy(session_integrity)
        observed_state["session_integrity"] = deepcopy(session_integrity)
    trace = [
        _trace("read_context", "completed", observed_state),
        _trace("check_session_integrity", "warning" if session_integrity.get("warnings") else "completed", session_integrity),
    ]
    teacher_analysis = teacher_input_analysis.analyze_teacher_input(teacher_message, runtime_state)
    trace.append(_trace("analyze_teacher_input", "completed", {
        "operation_intent": teacher_analysis.get("operation_intent"),
        "has_content_payload": bool(teacher_analysis.get("content_payload")),
        "feedback_type": ((teacher_analysis.get("feedback_signal") or {}).get("feedback_type") if isinstance(teacher_analysis.get("feedback_signal"), dict) else ""),
        "next_action": teacher_analysis.get("next_action"),
    }))

    if _looks_like_context_probe(teacher_message):
        response = _context_probe_response(request, observed_state, trace)
        return response, 200
    if _looks_like_unit_next_step_request(teacher_message, runtime_state):
        response = _unit_next_step_response(request, observed_state, trace)
        return response, 200
    if _looks_like_field_start(teacher_message):
        response = _field_start_response(request, runtime_state, observed_state, trace)
        return response, 200
    if _looks_like_field_skip(teacher_message, runtime_state):
        response = _field_skip_response(request, runtime_state, observed_state, trace)
        return response, 200
    if _looks_like_field_answer(teacher_message, runtime_state):
        response = _field_answer_response(request, runtime_state, observed_state, trace)
        return response, 200

    routing_request = _request_with_runtime_context({**request, "teacher_input_analysis": teacher_analysis}, runtime_state)
    decision = intent_router.resolve_intent_route(routing_request, teacher_message)
    public_decision = intent_router.public_decision(decision)
    public_decision["teacher_input_analysis"] = deepcopy(decision.get("teacher_input_analysis") or teacher_analysis)
    selected_action = capability_registry.with_capability_metadata(_select_action(decision))
    selected_action["selected_skill"] = skill_selector.select_skill(public_decision, selected_action)
    trace.append(_trace("route_intent", "completed", {
        "intent_id": (public_decision.get("intent") or {}).get("intent_id"),
        "context_policy": public_decision.get("context_policy"),
        "next_action": public_decision.get("next_action"),
        "skill_id": (selected_action.get("selected_skill") or {}).get("skill_id"),
    }))
    guard = _runtime_guard(selected_action, public_decision)
    semantic_guard = task_object_memory.semantic_guard(selected_action.get("action_id") or "", teacher_message, runtime_state)
    if not semantic_guard.get("accepted") and semantic_guard.get("redirected_to"):
        redirected = str(semantic_guard.get("redirected_to") or "")
        selected_action = capability_registry.with_capability_metadata(_select_action({**decision, "next_action": redirected}))
        selected_action["selected_skill"] = skill_selector.select_skill({**public_decision, "next_action": redirected}, selected_action)
        public_decision = {**public_decision, "next_action": redirected, "semantic_guard": semantic_guard}
        guard = _runtime_guard(selected_action, public_decision)
    trace.append(_trace("guard", "completed" if guard["accepted"] else "blocked", guard))
    if not guard["accepted"]:
        return _blocked_response(teacher_message, observed_state, public_decision, selected_action, guard, trace), 200

    if selected_action["action_id"] in {
        "answer_from_current_context",
        "ask_clarifying_question",
        "update_context_only",
        "show_course_catalog_if_available",
        "ask_teacher_to_choose_topic",
        "ask_for_textbook_or_grade_plan",
        "acknowledge_feedback_and_explain",
        "revise_current_candidate_using_teacher_content",
        "no_generation_reply_only",
        "reject_last_candidate",
        "start_semester_schedule_planning",
        "update_task_object_memory",
        "split_lesson_components",
        "ask_which_field_to_edit",
        "reply_only",
    }:
        response = _reply_only_response(teacher_message, observed_state, public_decision, selected_action, guard, trace, runtime_state)
        return response, 200

    dispatch_payload = _enrich_payload_for_dispatch(routing_request, public_decision, runtime_state)
    assistant_response, status_code = workbench_dry_run.ai_dry_run(dispatch_payload)
    trace.append(_trace("dispatch_action", "completed" if status_code < 400 else "failed", {
        "handler": "workbench_dry_run.ai_dry_run",
        "status_code": status_code,
        "selected_action": selected_action["action_id"],
    }))
    if status_code >= 400:
        return _wrap_runtime_response(
            teacher_message,
            observed_state,
            public_decision,
            selected_action,
            guard,
            trace,
            assistant_response,
        ), status_code
    response_observed_state = _observe_state({**request, **_context_from_assistant_response(assistant_response)})
    if observed_state.get("session_integrity"):
        response_observed_state["session_integrity"] = deepcopy(observed_state.get("session_integrity") or {})
    response = _wrap_runtime_response(
        teacher_message,
        response_observed_state,
        public_decision,
        selected_action,
        guard,
        trace,
        assistant_response,
    )
    return response, 200


def _wrap_runtime_response(
    teacher_message: str,
    observed_state: dict[str, Any],
    intent_route: dict[str, Any],
    selected_action: dict[str, Any],
    guard: dict[str, Any],
    trace: list[dict[str, Any]],
    assistant_response: dict[str, Any],
) -> dict[str, Any]:
    before_state = agent_state.build_runtime_state({"runtime_state": observed_state, **agent_state.state_to_context_payload(observed_state)})
    intent_id = str(((intent_route.get("intent") or {}).get("intent_id")) or "unknown")
    if not isinstance(selected_action.get("selected_skill"), dict) or not selected_action.get("selected_skill"):
        selected_action["selected_skill"] = skill_selector.select_skill(intent_route, selected_action)
    assistant_message = _assistant_message_with_assumption(
        str(assistant_response.get("assistant_message") or ""),
        intent_route,
    )
    canonical_route_context = _canonical_route_context(intent_route, observed_state)
    assistant_response = {
        **assistant_response,
        "assistant_message": assistant_message,
        "canonical_route_context": deepcopy(canonical_route_context),
        "route_source": "backend_runtime_router",
    }
    memory_preview = task_object_memory.update_memory_after_turn(
        before_state,
        teacher_message,
        intent_route,
        selected_action,
        assistant_response,
    )
    if memory_preview.get("current_task_object"):
        assistant_response["task_object_memory"] = deepcopy(memory_preview)
        assistant_response["current_task_object"] = deepcopy(memory_preview.get("current_task_object") or {})
    event = state_reducer.make_action_event(str(selected_action.get("action_id") or "reply_only"), intent_id, "completed", {
        "card_update_count": len(assistant_response.get("card_updates") or []),
        "has_last_candidate": bool(assistant_response.get("last_candidate")),
        "skill_id": (selected_action.get("selected_skill") or {}).get("skill_id"),
    })
    skill_call = state_reducer.make_skill_call(teacher_message, intent_route, selected_action, before_state)
    skill_result = state_reducer.make_skill_result(skill_call, assistant_response, selected_action)
    after_state = state_reducer.reduce_skill_result(before_state, event, assistant_response, skill_call, skill_result)
    state_patch = state_reducer.build_state_patch(before_state, after_state)
    response = {
        "success": bool(assistant_response.get("success", True)),
        "mode": RUNTIME_MODE,
        "runtime_version": RUNTIME_VERSION,
        "turn_id": _turn_id(observed_state, teacher_message),
        "teacher_message": teacher_message,
        "observed_state": observed_state,
        "intent": deepcopy(intent_route.get("intent") or {}),
        "next_action": selected_action.get("action_id") or "reply_only",
        "route_source": "backend_runtime_router",
        "canonical_route_context": deepcopy(canonical_route_context),
        "route_consistency": deepcopy(intent_route.get("route_consistency") or {}),
        "intent_route": intent_route,
        "selected_action": selected_action,
        "selected_skill": deepcopy(selected_action.get("selected_skill") or {}),
        "skill_call": deepcopy(skill_call),
        "skill_result": deepcopy(skill_result),
        "action_event": event,
        "state_patch": state_patch,
        "runtime_state": after_state,
        "runtime_guard": guard,
        "runtime_trace": trace,
        "assistant_response": deepcopy(assistant_response),
        "assistant_message": assistant_message,
        "execution_status": str(assistant_response.get("execution_status") or "completed"),
        "execution_success": bool(assistant_response.get("execution_success", True)),
        "autonomy_policy": deepcopy(intent_route.get("autonomy_policy") or {}),
        "confidence_policy": deepcopy(intent_route.get("confidence_policy") or {}),
        "assumption_text": str(intent_route.get("assumption_text") or ""),
        "assumption_source": str(intent_route.get("assumption_source") or ""),
        "teacher_can_correct": bool(intent_route.get("teacher_can_correct", False)),
        "teacher_input_analysis": deepcopy(intent_route.get("teacher_input_analysis") or {}),
        "card_updates": deepcopy(assistant_response.get("card_updates") or []),
        "next_actions": deepcopy(assistant_response.get("next_actions") or []),
        "candidate_updates": deepcopy([assistant_response.get("last_candidate")] if assistant_response.get("last_candidate") else []),
        "field_updates": deepcopy(assistant_response.get("field_updates") or []),
        "field_question_state": deepcopy(assistant_response.get("field_question_state") or {}),
        "semester_schedule_state": deepcopy(assistant_response.get("semester_schedule_state") or after_state.get("semester_schedule_state") or {}),
        "teacher_visible_status": _teacher_visible_status(after_state, selected_action),
        "current_task_object": deepcopy(after_state.get("current_task_object") or {}),
        "task_object_memory": deepcopy(after_state.get("task_object_memory") or {}),
        "last_candidate": deepcopy(assistant_response.get("last_candidate") or {}),
        "pending_candidate": deepcopy(assistant_response.get("pending_candidate") or {}),
        "safety_check": deepcopy(assistant_response.get("safety_check") or RESPONSE_SAFETY),
        "safety_flags": deepcopy(FALSE_SAFETY_FLAGS),
        "content_written": bool(assistant_response.get("content_written", False)),
        "formal_content_kept": assistant_response.get("formal_content_kept", True),
    }
    session_integrity = observed_state.get("session_integrity") if isinstance(observed_state.get("session_integrity"), dict) else {}
    if session_integrity:
        response["session_integrity"] = deepcopy(session_integrity)
        response["safety_warnings"] = list(session_integrity.get("warnings") or [])
    return _sanitize_runtime_response(response)


def _field_start_response(request: dict[str, Any], runtime_state: dict[str, Any], observed_state: dict[str, Any], trace: list[dict[str, Any]]) -> dict[str, Any]:
    topic = _topic_from_message(str(request.get("teacher_message") or "")) or observed_state.get("topic") or "色彩的碰撞"
    field_question_state = {
        "active": True,
        "unit_title": topic,
        "current_field": "学情分析",
        "current_field_teacher_name": "学生现在什么基础",
        "field_status": "asking",
        "progress_label": "单元基础",
        "teacher_confirm_required": True,
    }
    assistant_response = {
        "success": True,
        "mode": "field_question_start",
        "assistant_message": (
            f"**我们开始做《{topic}》单元字段追问。**\n\n"
            "- 先不生成完整教案。\n"
            "- 我会一步步问你能回答的问题。\n"
            "- 第一问：这批孩子对这个主题已经见过或做过什么？他们最可能喜欢哪里，又可能卡在哪里？"
        ),
        "card_updates": [{
            "card_id": "official_field_question_flow",
            "update_type": "open_card",
            "teacher_title": f"《{topic}》字段追问",
            "status": "preview",
            "candidate_text": "当前字段：学生现在什么基础。等待老师回答或跳过可选支架字段。",
            "teacher_summary": "字段追问已开始，当前只做备课预览。",
            "impact_targets": ["学情分析", "单元主题", "大观念", "基本问题"],
            "requires_teacher_acceptance": True,
            "locked_target": False,
        }],
        "field_updates": [{"field": "学情分析", "status": "正在追问", "teacher_visible_status": "等待老师回答"}],
        "field_question_state": field_question_state,
        "next_actions": [
            {"label": "回答当前字段", "action_id": "answer_official_field"},
            {"label": "稍后再说", "action_id": "reply_only"},
        ],
        "safety_check": deepcopy(RESPONSE_SAFETY),
    }
    trace.append(_trace("start_field_question_flow", "completed", {"unit_title": topic}))
    selected_action = capability_registry.with_capability_metadata({
        "action_id": "start_official_field_question_flow",
        "requires_generation": False,
        "safety_class": "field_preview_only",
    })
    guard = _runtime_guard(selected_action, {"teacher_reply": assistant_response["assistant_message"], "next_action": "start_official_field_question_flow"})
    return _wrap_runtime_response(
        str(request.get("teacher_message") or ""),
        {**observed_state, "topic": topic, "current_stage": "field_question"},
        {
            "success": True,
            "mode": "workbench_intent_router",
            "intent": {"intent_id": "official_field_question_start", "confidence": 0.9, "teacher_readable_reason": "老师要进入官方字段追问。"},
            "context_policy": "use_current_context",
            "next_action": "start_official_field_question_flow",
            "route_id": "official_field_question",
            "teacher_reply": assistant_response["assistant_message"],
            "guard": guard,
        },
        selected_action,
        guard,
        trace,
        assistant_response,
    )


def _field_skip_response(request: dict[str, Any], runtime_state: dict[str, Any], observed_state: dict[str, Any], trace: list[dict[str, Any]]) -> dict[str, Any]:
    field_state = runtime_state.get("field_question_state") if isinstance(runtime_state.get("field_question_state"), dict) else {}
    field_name = str(field_state.get("current_field") or "支架字段")
    teacher_name = str(field_state.get("current_field_teacher_name") or "这个支架")
    fallback = "小备会根据课题生成一个基础版本，后面你可以再改。"
    updated_field_state = {
        **field_state,
        "active": True,
        "current_field": field_name,
        "current_field_teacher_name": teacher_name,
        "field_status": "已先用基础候选占位",
        "source": "fallback",
        "fallback_text": fallback,
        "teacher_confirm_required": True,
    }
    assistant_response = {
        "success": True,
        "mode": "field_skip_with_fallback",
        "assistant_message": (
            "**可以先跳过。**\n\n"
            "- 小备会根据课题生成一个基础版本，后面你再改。\n"
            f"- 当前字段：{teacher_name}。\n"
            "- 右侧会显示为“已先用基础候选占位”。"
        ),
        "card_updates": [{
            "card_id": "official_field_question_flow",
            "update_type": "field_state_update",
            "teacher_title": "字段追问",
            "status": "preview",
            "candidate_text": f"{teacher_name}：已先用基础候选占位。",
            "teacher_summary": "这个字段已先用基础候选占位，后续可修改。",
            "impact_targets": [field_name],
            "requires_teacher_acceptance": True,
            "locked_target": False,
        }],
        "field_updates": [{"field": field_name, "status": "已先用基础候选占位", "teacher_visible_status": "后续可修改"}],
        "field_question_state": updated_field_state,
        "next_actions": [
            {"label": "继续下一个字段", "action_id": "answer_official_field"},
            {"label": "修改这个占位", "action_id": "modify_last_candidate"},
        ],
        "safety_check": deepcopy(RESPONSE_SAFETY),
    }
    trace.append(_trace("skip_field_with_fallback", "completed", {"field": field_name}))
    selected_action = capability_registry.with_capability_metadata({
        "action_id": "skip_official_field_with_fallback",
        "requires_generation": False,
        "safety_class": "field_preview_only",
    })
    guard = _runtime_guard(selected_action, {"teacher_reply": assistant_response["assistant_message"], "next_action": "skip_official_field_with_fallback"})
    return _wrap_runtime_response(
        str(request.get("teacher_message") or ""),
        {**observed_state, "current_stage": "field_question"},
        {
            "success": True,
            "mode": "workbench_intent_router",
            "intent": {"intent_id": "field_skip", "confidence": 0.86, "teacher_readable_reason": "老师希望暂时跳过当前字段。"},
            "context_policy": "use_current_context",
            "next_action": "skip_official_field_with_fallback",
            "route_id": "official_field_question",
            "teacher_reply": assistant_response["assistant_message"],
            "guard": guard,
        },
        selected_action,
        guard,
        trace,
        assistant_response,
    )


def _field_answer_response(request: dict[str, Any], runtime_state: dict[str, Any], observed_state: dict[str, Any], trace: list[dict[str, Any]]) -> dict[str, Any]:
    answer = str(request.get("teacher_message") or "").strip()
    field_state = runtime_state.get("field_question_state") if isinstance(runtime_state.get("field_question_state"), dict) else {}
    field_name = str(field_state.get("current_field") or "当前字段")
    teacher_name = str(field_state.get("current_field_teacher_name") or field_name)
    updated_field_state = {
        **field_state,
        "active": True,
        "current_field": field_name,
        "current_field_teacher_name": teacher_name,
        "field_status": "已生成候选，待确认",
        "teacher_answer": answer,
        "mapped_value": answer,
        "source": "teacher_answer",
        "teacher_confirm_required": True,
    }
    assistant_response = {
        "success": True,
        "mode": "field_answer",
        "assistant_message": (
            "**我先记下这条回答。**\n\n"
            f"- 当前字段：{teacher_name}。\n"
            "- 我已把你的回答整理成候选，右侧保持待确认。\n"
            "- 接下来可以继续下一个字段，或先修改这条。"
        ),
        "card_updates": [{
            "card_id": "official_field_question_flow",
            "update_type": "field_state_update",
            "teacher_title": "字段追问",
            "status": "preview",
            "candidate_text": f"{teacher_name}：{answer}",
            "teacher_summary": "已根据老师回答生成字段候选，等待确认。",
            "impact_targets": [field_name],
            "requires_teacher_acceptance": True,
            "locked_target": False,
        }],
        "field_updates": [{"field": field_name, "status": "候选待确认", "teacher_visible_status": "已根据回答整理"}],
        "field_question_state": updated_field_state,
        "next_actions": [
            {"label": "继续下一个字段", "action_id": "answer_official_field"},
            {"label": "修改这条", "action_id": "modify_last_candidate"},
        ],
        "safety_check": deepcopy(RESPONSE_SAFETY),
    }
    trace.append(_trace("answer_official_field", "completed", {"field": field_name}))
    selected_action = capability_registry.with_capability_metadata({
        "action_id": "answer_official_field",
        "requires_generation": False,
        "safety_class": "field_preview_only",
    })
    guard = _runtime_guard(selected_action, {"teacher_reply": assistant_response["assistant_message"], "next_action": "answer_official_field"})
    return _wrap_runtime_response(
        str(request.get("teacher_message") or ""),
        {**observed_state, "current_stage": "field_question"},
        {
            "success": True,
            "mode": "workbench_intent_router",
            "intent": {"intent_id": "field_answer", "confidence": 0.84, "teacher_readable_reason": "老师正在回答当前字段追问。"},
            "context_policy": "use_current_context",
            "next_action": "answer_official_field",
            "route_id": "official_field_question",
            "teacher_reply": assistant_response["assistant_message"],
            "guard": guard,
        },
        selected_action,
        guard,
        trace,
        assistant_response,
    )


def _context_probe_response(request: dict[str, Any], observed_state: dict[str, Any], trace: list[dict[str, Any]]) -> dict[str, Any]:
    candidate = _last_candidate_from_request(request)
    topic = observed_state.get("topic") or "当前课题"
    grade = observed_state.get("grade") or ""
    subject = observed_state.get("subject") or "美术"
    scope = _scope_text(observed_state)
    field_probe = _field_name_from_probe(str(request.get("teacher_message") or ""))
    if candidate:
        update = deepcopy(candidate.get("card_update_payload") or {})
        if update:
            update.setdefault("requires_teacher_acceptance", True)
            update.setdefault("locked_target", False)
        repaired_candidate = _candidate_with_repaired_field_rows(candidate, applied=True)
        update = deepcopy((repaired_candidate.get("card_update_payload") or update) if repaired_candidate else update)
        field_value = _field_value_from_update(update, field_probe) if field_probe else ""
        if field_probe and field_value:
            message = (
                f"**我看到了，{field_probe}已经在候选里。**\n\n"
                f"- {field_probe}：{field_value}\n"
                "- 我已按这版候选补齐右侧字段行。\n"
                "- 当前仍是本次备课预览，确认前不会进入最终成果包。"
            )
        else:
            message = (
                "**我读到了。**\n\n"
                f"- 最近候选：{grade}{subject}《{topic}》{scope}。\n"
                "- 我可以继续基于这版候选修改、放入右侧工作卡，或进入字段追问。\n"
                "- 当前仍是本次备课预览，确认前不会进入最终成果包。"
            )
        assistant_response = {
            "success": True,
            "mode": "answer_from_current_context",
            "assistant_message": message,
            "card_updates": [update] if update else [],
            "last_candidate": deepcopy(repaired_candidate or candidate),
            "pending_candidate": deepcopy(repaired_candidate or candidate),
            "next_actions": [
                {"label": "写进卡片", "action_id": "apply_last_candidate_to_preview"},
                {"label": "修改某个字段", "action_id": "modify_last_candidate"},
                {"label": "进入课时部分", "action_id": "generate_lesson_brief_candidate"},
            ],
            "safety_check": deepcopy(RESPONSE_SAFETY),
        }
    elif topic and topic != "当前课题":
        assistant_response = {
            "success": True,
            "mode": "answer_from_current_context",
            "assistant_message": (
                "**我读到当前上下文了。**\n\n"
                f"- 当前课题：{grade}{subject}《{topic}》{scope}。\n"
                "- 但我还没有读到可放入工作卡的最近候选正文。\n"
                "- 你可以让我先生成大单元框架、课时框架，或继续字段追问。"
            ),
            "card_updates": [],
            "next_actions": [
                {"label": "生成大单元框架", "action_id": "generate_unit_brief"},
                {"label": "生成课时框架", "action_id": "generate_lesson_brief"},
                {"label": "进入字段追问", "action_id": "start_field_question_flow"},
            ],
            "safety_check": deepcopy(RESPONSE_SAFETY),
        }
    else:
        assistant_response = {
            "success": True,
            "mode": "answer_from_current_context",
            "assistant_message": (
                "**我这边还没有读到上文候选。**\n\n"
                "- 你可以先告诉我课题和年级。\n"
                "- 例如：三年级的足球之光；如果是大单元，再补一句“这是一个大单元，有3课时”。"
            ),
            "card_updates": [],
            "next_actions": [
                {"label": "新开备课", "action_id": "ask_teacher_for_missing_slots"},
            ],
            "safety_check": deepcopy(RESPONSE_SAFETY),
        }
    trace.append(_trace("answer_context_probe", "completed", {"has_last_candidate": bool(candidate)}))
    selected_action = {
        "action_id": "answer_from_current_context",
        "handler": "runtime_context_probe",
        "requires_generation": False,
        "safety_class": "reply_only",
    }
    guard = _runtime_guard(selected_action, {"teacher_reply": assistant_response["assistant_message"], "next_action": "answer_from_current_context"})
    return _wrap_runtime_response(
        str(request.get("teacher_message") or ""),
        observed_state,
        {
            "success": True,
            "mode": "workbench_intent_router",
            "intent": {
                "intent_id": "context_probe",
                "confidence": 0.9,
                "teacher_readable_reason": "老师在确认小备是否读到了当前上下文。",
            },
            "context_policy": "use_current_context",
            "next_action": "answer_from_current_context",
            "route_id": "runtime_context_probe",
            "teacher_reply": assistant_response["assistant_message"],
            "guard": guard,
        },
        selected_action,
        guard,
        trace,
        assistant_response,
    )


def _unit_next_step_response(request: dict[str, Any], observed_state: dict[str, Any], trace: list[dict[str, Any]]) -> dict[str, Any]:
    candidate = _candidate_with_repaired_field_rows(_last_candidate_from_request(request), applied=True)
    topic = observed_state.get("topic") or candidate.get("topic") or "当前大单元"
    grade = observed_state.get("grade") or candidate.get("grade") or ""
    subject = observed_state.get("subject") or candidate.get("subject") or "美术"
    update = deepcopy(candidate.get("card_update_payload") or {})
    update.setdefault("card_id", "unit_brief_candidate")
    update.setdefault("update_type", "preview_update")
    update.setdefault("teacher_title", f"《{topic}》大单元候选")
    update.setdefault("status", "preview")
    update.setdefault("requires_teacher_acceptance", True)
    update.setdefault("locked_target", False)
    update["teacher_summary"] = "单元候选已在本次备课预览中。下一步建议进入课时部分，也可以先修改或重生成某个字段。"
    update["next_step_group"] = "lesson_component_recommendation"
    update["recommended_teacher_actions"] = [
        {"label": "修改某个字段", "fill": "我想修改大观念/基本问题/三课时安排中的一个字段"},
        {"label": "重新生成某个字段", "fill": "请重新生成大观念，其他字段先保留"},
        {"label": "进入课时部分", "fill": "进入课时部分，先拆第1课时、第2课时、第3课时的课时组件"},
    ]
    assistant_response = {
        "success": True,
        "mode": "unit_next_step_guidance",
        "assistant_message": (
            f"**下一步建议进入课时部分。**\n\n"
            f"- 当前已经有：{grade}{subject}《{topic}》大单元候选。\n"
            "- 你现在最常用的三个动作是：修改某个字段、重新生成某个字段、进入课时部分。\n"
            "- 如果单元主题和三课时方向基本可用，我建议先进入课时部分，把第1课时、第2课时、第3课时拆成可上课的组件。"
        ),
        "card_updates": [update] if update else [],
        "last_candidate": deepcopy(candidate),
        "pending_candidate": deepcopy(candidate),
        "next_actions": [
            {"label": "修改某个字段", "action_id": "modify_last_candidate"},
            {"label": "重新生成某个字段", "action_id": "generate_unit_brief_candidate"},
            {"label": "进入课时部分", "action_id": "generate_lesson_brief_candidate"},
        ],
        "safety_check": deepcopy(RESPONSE_SAFETY),
    }
    trace.append(_trace("unit_next_step_guidance", "completed", {"topic": topic, "has_last_candidate": bool(candidate)}))
    selected_action = capability_registry.with_capability_metadata({
        "action_id": "answer_from_current_context",
        "requires_generation": False,
        "safety_class": "reply_only",
    })
    guard = _runtime_guard(selected_action, {"teacher_reply": assistant_response["assistant_message"], "next_action": "answer_from_current_context"})
    return _wrap_runtime_response(
        str(request.get("teacher_message") or ""),
        {**observed_state, "topic": topic, "current_stage": "unit_next_step"},
        {
            "success": True,
            "mode": "workbench_intent_router",
            "intent": {
                "intent_id": "continue_current",
                "confidence": 0.86,
                "teacher_readable_reason": "老师在问当前大单元候选后的下一步。",
            },
            "context_policy": "use_current_context",
            "next_action": "answer_from_current_context",
            "route_id": "unit_next_step_guidance",
            "teacher_reply": assistant_response["assistant_message"],
            "guard": guard,
        },
        selected_action,
        guard,
        trace,
        assistant_response,
    )


def _reply_only_response(
    teacher_message: str,
    observed_state: dict[str, Any],
    intent_route: dict[str, Any],
    selected_action: dict[str, Any],
    guard: dict[str, Any],
    trace: list[dict[str, Any]],
    runtime_state: dict[str, Any] | None = None,
) -> dict[str, Any]:
    state = runtime_state if isinstance(runtime_state, dict) else {}
    action_id = str(selected_action.get("action_id") or "")
    if action_id == "update_task_object_memory":
        return _task_object_update_response(teacher_message, observed_state, state, intent_route, selected_action, guard, trace)
    if action_id == "split_lesson_components":
        return _lesson_component_split_response(teacher_message, observed_state, state, intent_route, selected_action, guard, trace)
    if action_id == "ask_which_field_to_edit":
        return _field_edit_request_response(teacher_message, observed_state, state, intent_route, selected_action, guard, trace)
    if action_id == "reject_last_candidate":
        return _reject_last_candidate_response(teacher_message, observed_state, state, intent_route, selected_action, guard, trace)
    if action_id == "start_semester_schedule_planning":
        return _semester_schedule_start_response(teacher_message, observed_state, state, intent_route, selected_action, guard, trace)
    if action_id in {"acknowledge_feedback_and_explain", "revise_current_candidate_using_teacher_content"}:
        return _feedback_acknowledgement_response(teacher_message, observed_state, state, intent_route, selected_action, guard, trace)
    assistant_response = {
        "success": True,
        "mode": "runtime_reply_only",
        "assistant_message": intent_route.get("teacher_reply") or "我先确认你的下一步意图，再继续处理当前备课。",
        "card_updates": [],
        "next_actions": intent_route.get("next_actions") or [],
        "safety_check": deepcopy(RESPONSE_SAFETY),
    }
    candidate = runtime_state.get("last_candidate") if isinstance(runtime_state.get("last_candidate"), dict) else {}
    if candidate:
        assistant_response["last_candidate"] = deepcopy(candidate)
        assistant_response["pending_candidate"] = deepcopy(runtime_state.get("pending_candidate") or candidate)
    if runtime_state.get("rejected_candidate_ids"):
        assistant_response["rejected_candidate_ids"] = list(runtime_state.get("rejected_candidate_ids") or [])
    if runtime_state.get("accepted_candidate_ids"):
        assistant_response["accepted_candidate_ids"] = list(runtime_state.get("accepted_candidate_ids") or [])
    if _is_rejected_apply_block(intent_route, assistant_response, state):
        assistant_response["mode"] = "candidate_apply_blocked"
        assistant_response["card_updates"] = [_candidate_apply_blocked_card(state)]
    return _wrap_runtime_response(teacher_message, observed_state, intent_route, selected_action, guard, trace, assistant_response)


def _semester_schedule_start_response(
    teacher_message: str,
    observed_state: dict[str, Any],
    runtime_state: dict[str, Any],
    intent_route: dict[str, Any],
    selected_action: dict[str, Any],
    guard: dict[str, Any],
    trace: list[dict[str, Any]],
) -> dict[str, Any]:
    semantic_state = _semester_semantic_state(teacher_message, observed_state, runtime_state)
    fields = semantic_state.get("fields") if isinstance(semantic_state.get("fields"), dict) else {}
    profile_hints = semantic_state.get("profile_hints") if isinstance(semantic_state.get("profile_hints"), dict) else {}
    grade_subject = str(fields.get("gradeSubject") or "").strip()
    assistant_message = _semester_semantic_message(semantic_state)
    card_updates = [{
        "card_id": "semester_schedule_planning",
        "update_type": "open_card",
        "teacher_title": "学期课务安排",
        "status": "teacher_review_required",
        "teacher_summary": _semester_card_summary(semantic_state),
        "candidate_text": _semester_candidate_text(semantic_state),
        "field_rows": _semester_field_rows(semantic_state),
        "semester_schedule_state": deepcopy(semantic_state),
        "impact_targets": ["学期课务日程表", "教学工作计划预览", "待确认项"],
        "recommended_teacher_actions": _semester_recommended_actions(semantic_state),
        "requires_teacher_acceptance": True,
        "locked_target": False,
    }]
    assistant_response = {
        "success": True,
        "mode": "semester_schedule_start",
        "assistant_message": assistant_message,
        "card_updates": card_updates,
        "semester_schedule_state": deepcopy(semantic_state),
        "next_actions": [
            {"label": _semester_next_action_label(semantic_state), "action_id": "semester_basic_info_collect"},
        ],
        "safety_check": deepcopy(RESPONSE_SAFETY),
    }
    trace.append(_trace("semester_schedule_start", "completed", {
        "grade_subject": grade_subject,
        "next_slot": semantic_state.get("active_slot") or "",
        "profile_grade_options": profile_hints.get("grade_options") or [],
        "direct_plan_generation": False,
    }))
    return _wrap_runtime_response(
        teacher_message,
        {**observed_state, "topic": "学期课务安排", "design_scope": "semester", "current_stage": "semester_schedule_negotiation"},
        intent_route,
        selected_action,
        guard,
        trace,
        assistant_response,
    )


SEMESTER_SLOT_ORDER = ["semester", "gradeSubject", "weeklyLessons", "activityWeeks", "textbookCatalog"]
SEMESTER_SLOT_LABELS = {
    "semester": "学期",
    "gradeSubject": "年级学科",
    "weeklyLessons": "每周课时",
    "activityWeeks": "活动周",
    "textbookCatalog": "教材目录",
}
GRADE_TEXT = {
    "1": "一年级",
    "2": "二年级",
    "3": "三年级",
    "4": "四年级",
    "5": "五年级",
    "6": "六年级",
    "7": "七年级",
    "8": "八年级",
    "9": "九年级",
}
ZH_NUMBER_TO_DIGIT = {
    "一": "1",
    "二": "2",
    "两": "2",
    "三": "3",
    "四": "4",
    "五": "5",
    "六": "6",
    "七": "7",
    "八": "8",
    "九": "9",
}
SCHOOL_EVENT_KEYWORDS = ["创艺节", "艺术节", "运动会", "考试周", "期末展示", "期末复习", "校庆", "项目周", "活动周"]


def _semester_semantic_state(teacher_message: str, observed_state: dict[str, Any], runtime_state: dict[str, Any]) -> dict[str, Any]:
    previous = runtime_state.get("semester_schedule_state") if isinstance(runtime_state.get("semester_schedule_state"), dict) else {}
    fields = {
        "semester": "",
        "gradeSubject": "",
        "weeklyLessons": "",
        "activityWeeks": "",
        "textbookCatalog": "",
        **(deepcopy(previous.get("fields")) if isinstance(previous.get("fields"), dict) else {}),
    }
    text = str(teacher_message or "").strip()
    active_slot = str(previous.get("active_slot") or "").strip()
    profile = runtime_state.get("teacher_profile") if isinstance(runtime_state.get("teacher_profile"), dict) else {}
    profile_hints = _semester_profile_hints(profile, observed_state, runtime_state)
    updated_slots: list[str] = []

    extracted_semester = _extract_semester_label(text)
    if extracted_semester:
        fields["semester"] = extracted_semester
        updated_slots.append("semester")

    extracted_grade_subject = _extract_grade_subject(text, profile_hints)
    if extracted_grade_subject:
        fields["gradeSubject"] = extracted_grade_subject
        updated_slots.append("gradeSubject")

    extracted_weekly = _extract_weekly_lessons_text(text)
    if extracted_weekly:
        fields["weeklyLessons"] = extracted_weekly
        updated_slots.append("weeklyLessons")

    extracted_events = _extract_activity_weeks(text, active_slot)
    if extracted_events:
        fields["activityWeeks"] = extracted_events
        updated_slots.append("activityWeeks")

    if active_slot and active_slot not in updated_slots and not _looks_like_semester_start(text):
        if active_slot == "semester" and text:
            maybe_semester = _extract_semester_label(text)
            if maybe_semester:
                fields["semester"] = maybe_semester
                updated_slots.append("semester")
        elif active_slot == "gradeSubject" and text:
            inferred = _grade_subject_from_short_answer(text, profile_hints)
            if inferred:
                fields["gradeSubject"] = inferred
                updated_slots.append("gradeSubject")
        elif active_slot == "weeklyLessons" and text:
            weekly = _extract_weekly_lessons_text(text) or _weekly_lessons_from_short_answer(text)
            if weekly:
                fields["weeklyLessons"] = weekly
                updated_slots.append("weeklyLessons")
        elif active_slot == "activityWeeks" and text:
            fields["activityWeeks"] = text
            updated_slots.append("activityWeeks")

    if not fields.get("gradeSubject"):
        grade_options = profile_hints.get("grade_options") or []
        subject = str(profile_hints.get("subject") or "美术").strip()
        if len(grade_options) == 1:
            fields["gradeSubject"] = f"{grade_options[0]}{subject}".strip()
            updated_slots.append("gradeSubject")
    if fields.get("gradeSubject") and not fields.get("weeklyLessons"):
        weekly_from_profile = _weekly_lessons_for_grade(fields.get("gradeSubject"), profile_hints)
        if weekly_from_profile:
            fields["weeklyLessons"] = weekly_from_profile
            updated_slots.append("weeklyLessons")

    missing = [slot for slot in SEMESTER_SLOT_ORDER if not str(fields.get(slot) or "").strip()]
    next_slot = missing[0] if missing else ""
    return {
        "state_version": "070B20_semester_semantic_slots_v1",
        "fields": fields,
        "active_slot": next_slot,
        "missing_slots": missing,
        "updated_slots": _unique_list(updated_slots),
        "profile_hints": profile_hints,
        "ready": not missing,
        "source": {
            "teacher_message_used": bool(text),
            "teacher_profile_used": bool(profile_hints.get("grade_options") or profile_hints.get("subject")),
            "direct_plan_generation": False,
        },
    }


def _semester_profile_hints(profile: dict[str, Any], observed_state: dict[str, Any], runtime_state: dict[str, Any]) -> dict[str, Any]:
    subject = _first_text_local(profile.get("subject"), observed_state.get("subject"), runtime_state.get("subject"), "美术")
    grade_options = _grade_options_from_profile(profile)
    preferred = _normalize_grade_text(profile.get("preferredGrade") or "")
    weekly_by_grade: dict[str, str] = {}
    for row in profile.get("gradeScheduleRows") or []:
        if not isinstance(row, dict):
            continue
        grade = _normalize_grade_text(row.get("grade") or "")
        weekly = _normalize_weekly_lessons(row.get("weeklyLessons") or row.get("weekly_lessons") or "")
        if grade and weekly:
            weekly_by_grade[grade] = weekly
            if grade not in grade_options:
                grade_options.append(grade)
    return {
        "subject": subject,
        "grade_options": _unique_list(grade_options),
        "preferred_grade": preferred,
        "weekly_lessons_by_grade": weekly_by_grade,
        "schedule_source": _first_text_local(profile.get("scheduleSource"), profile.get("accountSource")),
    }


def _grade_options_from_profile(profile: dict[str, Any]) -> list[str]:
    options: list[str] = []
    text_sources = [
        profile.get("teachingGrades"),
        profile.get("preferredGrade"),
        profile.get("commonClasses"),
    ]
    for row in profile.get("scheduleRows") or []:
        if isinstance(row, dict):
            text_sources.append(row.get("className") or row.get("class_name"))
    for item in text_sources:
        source = str(item or "")
        for match in re.finditer(r"([一二两三四五六七八九\d])\s*年级", source):
            grade = _normalize_grade_text(match.group(0))
            if grade:
                options.append(grade)
        for match in re.finditer(r"([一二两三四五六七八九])\s*[（(]\d+[）)]班?", source):
            grade = _normalize_grade_text(match.group(1))
            if grade:
                options.append(grade)
    return _unique_list(options)


def _extract_semester_label(text: str) -> str:
    compact = re.sub(r"\s+", "", str(text or ""))
    if not compact:
        return ""
    year_match = re.search(r"(20\d{2})(?:年)?(?:-|到|至|—|~)?(20\d{2})?", compact)
    term = ""
    if any(key in compact for key in ["第一学期", "上学期"]):
        term = "第一学期"
    elif any(key in compact for key in ["第二学期", "下学期"]):
        term = "第二学期"
    if year_match and term:
        start = year_match.group(1)
        end = year_match.group(2) or str(int(start) + 1)
        return f"{start}-{end}学年{term}"
    if term and any(key in compact for key in ["本学期", "这个学期", "这学期"]):
        return term
    return ""


def _extract_grade_subject(text: str, profile_hints: dict[str, Any]) -> str:
    compact = re.sub(r"\s+", "", str(text or ""))
    grade = ""
    match = re.search(r"([一二两三四五六七八九\d]+)年级", compact)
    if match:
        grade = _normalize_grade_text(match.group(0))
    if not grade:
        return ""
    subject = _extract_subject_local(compact) or str(profile_hints.get("subject") or "美术")
    return f"{grade}{subject}".strip()


def _grade_subject_from_short_answer(text: str, profile_hints: dict[str, Any]) -> str:
    compact = re.sub(r"\s+", "", str(text or ""))
    grade = _normalize_grade_text(compact)
    if not grade:
        match = re.search(r"([一二两三四五六七八九\d])", compact)
        grade = _normalize_grade_text(match.group(1)) if match else ""
    if not grade:
        return ""
    subject = _extract_subject_local(compact) or str(profile_hints.get("subject") or "美术")
    return f"{grade}{subject}".strip()


def _extract_weekly_lessons_text(text: str) -> str:
    compact = re.sub(r"\s+", "", str(text or ""))
    patterns = [
        r"(?:每周|一周|周课时)([一二两三四五六七八九十\d]+)(?:节|课时)",
        r"(?:每周|一周)上([一二两三四五六七八九十\d]+)(?:节|课时)",
    ]
    for pattern in patterns:
        match = re.search(pattern, compact)
        if match:
            number = _number_text_to_digit(match.group(1))
            return f"每周{number}节" if number else ""
    return ""


def _weekly_lessons_from_short_answer(text: str) -> str:
    compact = re.sub(r"\s+", "", str(text or ""))
    match = re.search(r"^([一二两三四五六七八九十\d]+)(?:节|课时)?$", compact)
    if not match:
        return ""
    number = _number_text_to_digit(match.group(1))
    return f"每周{number}节" if number else ""


def _extract_activity_weeks(text: str, active_slot: str) -> str:
    compact = re.sub(r"\s+", "", str(text or ""))
    if not compact:
        return ""
    if active_slot == "activityWeeks" and any(term in compact for term in ["没有", "暂无", "不清楚", "待确认"]):
        return str(text).strip()
    if any(term in compact for term in SCHOOL_EVENT_KEYWORDS):
        return str(text).strip()
    return ""


def _weekly_lessons_for_grade(grade_subject: Any, profile_hints: dict[str, Any]) -> str:
    grade = _normalize_grade_text(str(grade_subject or ""))
    by_grade = profile_hints.get("weekly_lessons_by_grade") if isinstance(profile_hints.get("weekly_lessons_by_grade"), dict) else {}
    return str(by_grade.get(grade) or "").strip()


def _semester_semantic_message(state: dict[str, Any]) -> str:
    fields = state.get("fields") if isinstance(state.get("fields"), dict) else {}
    profile_hints = state.get("profile_hints") if isinstance(state.get("profile_hints"), dict) else {}
    updated = state.get("updated_slots") if isinstance(state.get("updated_slots"), list) else []
    active_slot = str(state.get("active_slot") or "")
    lines: list[str] = []
    if not updated:
        lines.extend([
            "可以，我们先做“学期课务安排”。",
            "",
            "学期计划不能在信息不全时直接写成通用文档。先把课务日程排清楚，再生成教学工作计划预览。",
            "这一轮先确认学期；确认后我会结合老师资料继续问哪个年级学科、每周课时、活动周和教材目录。",
        ])
    else:
        lines.extend([
            "我先按你的话更新右侧基础信息。",
            "",
            *_semester_updated_lines(fields, updated),
            "",
            "现在继续补还缺的关键项，确认前我不生成通用学期计划。",
        ])
    profile_line = _semester_profile_hint_line(profile_hints, active_slot)
    if profile_line:
        lines.extend(["", profile_line])
    if state.get("ready"):
        lines.extend([
            "",
            "基础信息已经齐了。下一步我可以根据校历周次、活动周和教材目录先生成课务日程候选，仍然需要你确认后才进入教学工作计划预览。",
        ])
    else:
        lines.extend(["", _semester_question_for_slot(active_slot, profile_hints)])
    return "\n".join(lines)


def _semester_updated_lines(fields: dict[str, Any], updated: list[str]) -> list[str]:
    result: list[str] = []
    for slot in SEMESTER_SLOT_ORDER:
        if slot in updated and fields.get(slot):
            result.append(f"- {SEMESTER_SLOT_LABELS[slot]}：{fields.get(slot)}")
    return result


def _semester_profile_hint_line(profile_hints: dict[str, Any], active_slot: str) -> str:
    grades = profile_hints.get("grade_options") or []
    subject = str(profile_hints.get("subject") or "").strip()
    if active_slot == "gradeSubject" and len(grades) > 1:
        return f"我看到你的资料里常用年级有{'、'.join(grades)}，学科是{subject or '美术'}。这次学期计划具体做哪个年级？"
    if active_slot == "gradeSubject" and len(grades) == 1:
        return f"我看到你的资料里主要是{grades[0]}{subject or '美术'}，你确认沿用这个年级学科吗？"
    return ""


def _semester_question_for_slot(slot: str, profile_hints: dict[str, Any]) -> str:
    if slot == "semester":
        return "我先确认一个关键问题：这是哪个学期，也就是哪个学年、第一学期还是第二学期？例如：2025-2026学年第二学期。"
    if slot == "gradeSubject":
        grades = profile_hints.get("grade_options") or []
        if len(grades) > 1:
            return f"请直接回一个年级，比如：{grades[0]}，或{grades[1]}。"
        return "请确认年级学科，比如：三年级美术。"
    if slot == "weeklyLessons":
        return "这个年级每周几节美术课？例如：每周1节，或每周2节。"
    if slot == "activityWeeks":
        return "这个学期有哪些活动周、考试周、运动会、艺术节或期末展示周需要避开？如果暂时没有，也可以说“暂无活动周”。"
    if slot == "textbookCatalog":
        return "最后需要教材目录。请在右侧上传教材目录文件，或先说明你手头是否有目录照片、电子教材或已有教学计划。"
    return "我先确认一下还缺的课务信息。"


def _semester_field_rows(state: dict[str, Any]) -> list[dict[str, str]]:
    fields = state.get("fields") if isinstance(state.get("fields"), dict) else {}
    profile_hints = state.get("profile_hints") if isinstance(state.get("profile_hints"), dict) else {}
    grade_hint = ""
    if not fields.get("gradeSubject") and len(profile_hints.get("grade_options") or []) > 1:
        grade_hint = "资料提示：" + "、".join(profile_hints.get("grade_options") or []) + "，待老师选择"
    return [
        {"field": "学期", "value": str(fields.get("semester") or "等待老师确认")},
        {"field": "年级学科", "value": str(fields.get("gradeSubject") or grade_hint or "等待老师确认")},
        {"field": "每周课时", "value": str(fields.get("weeklyLessons") or "等待老师确认")},
        {"field": "活动周", "value": str(fields.get("activityWeeks") or "等待老师确认")},
        {"field": "教材目录", "value": str(fields.get("textbookCatalog") or "等待上传教材目录")},
    ]


def _semester_card_summary(state: dict[str, Any]) -> str:
    missing = [SEMESTER_SLOT_LABELS.get(slot, slot) for slot in state.get("missing_slots") or []]
    if not missing:
        return "基础信息已补齐，可以进入课务日程候选；确认前不生成正式成果。"
    return "还缺：" + "、".join(missing) + "；小备会继续追问，不直接生成教学工作计划正文。"


def _semester_candidate_text(state: dict[str, Any]) -> str:
    fields = state.get("fields") if isinstance(state.get("fields"), dict) else {}
    known = [f"{SEMESTER_SLOT_LABELS[key]}：{value}" for key, value in fields.items() if value and key in SEMESTER_SLOT_LABELS]
    return "已确认：" + "；".join(known) if known else "等待老师补充：学期、年级学科、每周课时、活动周和教材目录。"


def _semester_recommended_actions(state: dict[str, Any]) -> list[dict[str, str]]:
    slot = str(state.get("active_slot") or "")
    label = _semester_next_action_label(state)
    fill = {
        "semester": "2025-2026学年第二学期",
        "gradeSubject": "三年级美术",
        "weeklyLessons": "每周2节",
        "activityWeeks": "暂无活动周，期末两周不排新课",
        "textbookCatalog": "我准备上传教材目录",
    }.get(slot, "继续生成课务日程候选")
    return [{"label": label, "fill": fill}]


def _semester_next_action_label(state: dict[str, Any]) -> str:
    slot = str(state.get("active_slot") or "")
    if not slot:
        return "生成课务日程候选"
    return "补充" + SEMESTER_SLOT_LABELS.get(slot, "基础信息")


def _normalize_grade_text(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    match = re.search(r"([一二两三四五六七八九\d])\s*年级", text)
    token = match.group(1) if match else text[:1]
    digit = ZH_NUMBER_TO_DIGIT.get(token, token if token.isdigit() else "")
    return GRADE_TEXT.get(digit, "")


def _extract_subject_local(text: str) -> str:
    compact = re.sub(r"\s+", "", str(text or ""))
    for subject in ["美术", "艺术", "体育", "音乐", "语文", "数学", "英语"]:
        if subject in compact:
            return subject
    return ""


def _normalize_weekly_lessons(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    if "每周" in text and ("节" in text or "课时" in text):
        return text
    match = re.search(r"([一二两三四五六七八九十\d]+)", text)
    number = _number_text_to_digit(match.group(1)) if match else ""
    return f"每周{number}节" if number else ""


def _number_text_to_digit(value: Any) -> str:
    text = str(value or "").strip()
    if text.isdigit():
        return text
    total = 0
    if text == "十":
        return "10"
    if "十" in text:
        left, _, right = text.partition("十")
        total += int(ZH_NUMBER_TO_DIGIT.get(left, "1") or "1") * 10
        if right:
            total += int(ZH_NUMBER_TO_DIGIT.get(right, "0") or "0")
        return str(total) if total else ""
    return ZH_NUMBER_TO_DIGIT.get(text, "")


def _looks_like_semester_start(text: str) -> bool:
    compact = re.sub(r"\s+", "", str(text or ""))
    return any(term in compact for term in ["学期计划", "学期规划", "学期课务", "课务安排", "教学工作计划"])


def _first_text_local(*values: Any) -> str:
    for value in values:
        text = str(value or "").strip()
        if text:
            return text
    return ""


def _unique_list(values: list[Any]) -> list[Any]:
    result: list[Any] = []
    for value in values:
        if value in (None, "", [], {}):
            continue
        if value not in result:
            result.append(value)
    return result


def _feedback_acknowledgement_response(
    teacher_message: str,
    observed_state: dict[str, Any],
    runtime_state: dict[str, Any],
    intent_route: dict[str, Any],
    selected_action: dict[str, Any],
    guard: dict[str, Any],
    trace: list[dict[str, Any]],
) -> dict[str, Any]:
    analysis = intent_route.get("teacher_input_analysis") if isinstance(intent_route.get("teacher_input_analysis"), dict) else {}
    content_payload = analysis.get("content_payload") if isinstance(analysis.get("content_payload"), dict) else {}
    previous = task_object_memory.build_memory_state(runtime_state).get("current_task_object") or {}
    task_object = teacher_input_analysis.merge_analysis_into_task_object(previous, analysis)
    title = task_object.get("title") or observed_state.get("topic") or runtime_state.get("current_topic") or "当前任务"
    summary_lines = _content_payload_summary_lines(content_payload)
    if summary_lines:
        assistant_message = "\n".join([
            "你说得对，刚才那版像占位模板，不应该继续生成课程简报或教案。",
            "",
            "我先把这条理解为“占位信息过多 / 输出不够真实”的反馈，同时保留你给的新信息：",
            *[f"- {line}" for line in summary_lines],
            "",
            "接下来如果继续处理，我会基于这些信息重新整理成表格式课时组件；确认前不会进入最终成果包。",
        ])
        candidate_text = "\n".join(summary_lines)
        card_updates = [{
            "card_id": "task_object_memory_summary",
            "update_type": "preview_update",
            "teacher_title": f"《{title}》任务信息补充",
            "status": "preview",
            "candidate_text": candidate_text,
            "teacher_summary": "已保留老师补充的信息，暂不继续生成新候选。",
            "impact_targets": ["课时拆分", "候选重做", "字段修改"],
            "requires_teacher_acceptance": True,
            "locked_target": False,
        }]
        mode = "feedback_with_content_payload"
    else:
        assistant_message = (
            "你说得对，这里像占位模板，不应该继续生成教案。"
            "我先把这条标记为“占位信息过多 / 输出不够真实”的反馈。"
            "接下来可以重新生成一版更具体的课时组件，或按表格结构重做。"
        )
        card_updates = []
        mode = "feedback_acknowledgement"
    assistant_response = {
        "success": True,
        "mode": mode,
        "assistant_message": assistant_message,
        "card_updates": card_updates,
        "teacher_input_analysis": deepcopy(analysis),
        "next_actions": [
            {"label": "按表格重做课时组件", "action_id": "split_lesson_components"},
            {"label": "重新生成一版候选", "action_id": "modify_last_candidate"},
        ],
        "safety_check": deepcopy(RESPONSE_SAFETY),
    }
    candidate = runtime_state.get("last_candidate") if isinstance(runtime_state.get("last_candidate"), dict) else {}
    if candidate:
        assistant_response["last_candidate"] = deepcopy(candidate)
        assistant_response["pending_candidate"] = deepcopy(runtime_state.get("pending_candidate") or candidate)
    trace.append(_trace("feedback_acknowledgement", "completed", {
        "has_content_payload": bool(content_payload),
        "title": title,
    }))
    return _wrap_runtime_response(
        teacher_message,
        {**observed_state, "topic": title, "current_task_object": task_object},
        intent_route,
        selected_action,
        guard,
        trace,
        assistant_response,
    )


def _task_object_update_response(
    teacher_message: str,
    observed_state: dict[str, Any],
    runtime_state: dict[str, Any],
    intent_route: dict[str, Any],
    selected_action: dict[str, Any],
    guard: dict[str, Any],
    trace: list[dict[str, Any]],
) -> dict[str, Any]:
    previous = task_object_memory.build_memory_state(runtime_state).get("current_task_object") or {}
    task_object = task_object_memory.extract_task_object_from_message(
        teacher_message,
        intent_route.get("resolved_context") if isinstance(intent_route.get("resolved_context"), dict) else {},
        previous,
    )
    task_object = teacher_input_analysis.merge_analysis_into_task_object(
        task_object,
        intent_route.get("teacher_input_analysis") if isinstance(intent_route.get("teacher_input_analysis"), dict) else {},
    )
    title = task_object.get("title") or observed_state.get("topic") or "当前任务"
    materials = "、".join(task_object.get("materials") or []) or "沿用原材料方向"
    notes = "；".join(task_object.get("lesson_notes") or []) or "课时侧重待继续确认"
    lesson_requirements = _readable_lesson_requirements(task_object.get("lesson_requirements") or [])
    if lesson_requirements:
        notes = "；".join([notes, lesson_requirements]) if notes and notes != "课时侧重待继续确认" else lesson_requirements
    constraints = "；".join(task_object.get("constraints") or [])
    budget = str(task_object.get("budget_constraint") or "").strip()
    assistant_response = {
        "success": True,
        "mode": "task_object_memory_update",
        "assistant_message": (
            f"**收到，我先更新《{title}》任务对象。**\n\n"
            f"- 材料方向：{materials}。\n"
            f"- 课时侧重：{notes}。\n"
            f"- 限制条件：{constraints or budget or '暂无额外限制'}。\n"
            "- 这一步只更新当前备课理解，不重生成整套大单元框架。"
        ),
        "card_updates": [{
            "card_id": "task_object_memory_summary",
            "update_type": "preview_update",
            "teacher_title": f"《{title}》任务摘要",
            "status": "preview",
            "candidate_text": f"材料方向：{materials}\n课时侧重：{notes}\n限制条件：{constraints or budget or '暂无额外限制'}",
            "teacher_summary": "已补充当前任务对象信息，未重生成候选。",
            "impact_targets": ["课时拆分", "字段修改", "任务单候选"],
            "requires_teacher_acceptance": True,
            "locked_target": False,
        }],
        "next_actions": [
            {"label": "进入课时部分", "action_id": "split_lesson_components"},
            {"label": "修改某个字段", "action_id": "ask_which_field_to_edit"},
            {"label": "生成任务单", "action_id": "generate_task_sheet_candidate"},
        ],
        "safety_check": deepcopy(RESPONSE_SAFETY),
    }
    candidate = runtime_state.get("last_candidate") if isinstance(runtime_state.get("last_candidate"), dict) else {}
    if candidate:
        assistant_response["last_candidate"] = deepcopy(candidate)
        assistant_response["pending_candidate"] = deepcopy(runtime_state.get("pending_candidate") or candidate)
    trace.append(_trace("task_object_memory_update", "completed", {"title": title, "materials": task_object.get("materials") or []}))
    return _wrap_runtime_response(
        teacher_message,
        {**observed_state, "topic": title, "current_task_object": task_object},
        intent_route,
        selected_action,
        guard,
        trace,
        assistant_response,
    )


def _lesson_component_split_response(
    teacher_message: str,
    observed_state: dict[str, Any],
    runtime_state: dict[str, Any],
    intent_route: dict[str, Any],
    selected_action: dict[str, Any],
    guard: dict[str, Any],
    trace: list[dict[str, Any]],
) -> dict[str, Any]:
    previous = task_object_memory.build_memory_state(runtime_state).get("current_task_object") or {}
    task_object = task_object_memory.extract_task_object_from_message(
        teacher_message,
        intent_route.get("resolved_context") if isinstance(intent_route.get("resolved_context"), dict) else {},
        previous,
    )
    task_object = teacher_input_analysis.merge_analysis_into_task_object(
        task_object,
        intent_route.get("teacher_input_analysis") if isinstance(intent_route.get("teacher_input_analysis"), dict) else {},
    )
    title = task_object.get("title") or observed_state.get("topic") or "当前大单元"
    grade = task_object.get("grade") or observed_state.get("grade") or ""
    subject = task_object.get("subject") or observed_state.get("subject") or "美术"
    lessons = int(task_object.get("planned_lessons") or observed_state.get("planned_lessons") or 3)
    materials = "、".join(task_object.get("materials") or []) or "现有材料"
    lesson_requirements = _lesson_requirement_map(task_object.get("lesson_requirements") or [])
    first_requirement = lesson_requirements.get(1) or ""
    lesson_components = [
        {
            "lesson_no": "第1课时",
            "lesson_goal": "认识微缩足球场景的比例关系，完成材料与技法试做。" + (f" 依据老师要求：{first_requirement}。" if first_requirement else ""),
            "technique_focus": "超轻彩泥捏塑、压印、组合；废旧纸板裁切与底座连接。",
            "materials_use": materials,
            "teacher_demo": "示范球员身体比例、足球动态姿势拆分和纸板底座固定方法。",
            "student_task": "完成一个足球人物动态小样和一块球场局部底座。",
            "learning_evidence": "技法练习照片、小样作品、材料连接记录。",
            "refine_point": "是否需要加强动作表现和连接牢固度。",
        },
        {
            "lesson_no": "第2课时",
            "lesson_goal": "分组推进球场、人物、球门和观众席等关键组件制作。",
            "technique_focus": "彩泥细节塑形、纸板空间搭建、局部色彩统一。",
            "materials_use": materials,
            "teacher_demo": "示范人物与场景比例对齐、球门支架制作和细节粘接顺序。",
            "student_task": "完成本组核心组件，并记录一次调整前后的变化。",
            "learning_evidence": "组件清单、制作过程照片、调整说明。",
            "refine_point": "是否需要增加分层任务，区分基础组件和挑战组件。",
        },
        {
            "lesson_no": "第3课时",
            "lesson_goal": "组合完整微缩模型，完成展示说明并准备创艺节呈现。",
            "technique_focus": "整体组合、局部修饰、展示标签与作品说明。",
            "materials_use": materials,
            "teacher_demo": "示范作品摆位、标签书写和展示时的讲述顺序。",
            "student_task": "完成模型组合，写出作品说明，参与小组互评。",
            "learning_evidence": "完成作品、作品说明、互评记录。",
            "refine_point": "是否需要统一底座规格和展示评价表。",
        },
    ][:lessons]
    candidate_text = "\n".join([
        "课时拆分骨架（不是完整课时教案，后面可继续精修）",
        "",
        "| 课时 | 课时目标 | 技法重点 | 材料使用 | 教师示范 | 学生任务 | 学习证据 | 可精修点 |",
        "|---|---|---|---|---|---|---|---|",
        *[
            "| {lesson_no} | {lesson_goal} | {technique_focus} | {materials_use} | {teacher_demo} | {student_task} | {learning_evidence} | {refine_point} |".format(**item)
            for item in lesson_components
        ],
    ])
    card_update = {
        "card_id": "lesson_component_split",
        "update_type": "open_card",
        "teacher_title": f"《{title}》课时组件拆分",
        "status": "candidate",
        "candidate_text": candidate_text,
        "teacher_summary": "已进入课时部分，先给出表格化课时拆分骨架，后续可继续精修成完整课时设计。",
        "impact_targets": ["课时教案", "学生任务单", "学习证据"],
        "requires_teacher_acceptance": True,
        "locked_target": False,
        "lesson_components": lesson_components,
    }
    candidate = {
        "candidate_id": f"{runtime_state.get('session_id') or observed_state.get('session_id') or 'wb'}_lesson_component_split",
        "candidate_type": "lesson_component_split_candidate",
        "topic": title,
        "grade": grade,
        "subject": subject,
        "design_scope": "unit",
        "planned_lessons": lessons,
        "candidate_text": candidate_text,
        "card_update_payload": deepcopy(card_update),
        "target_card": "current_task",
        "status": "pending_teacher_decision",
        "teacher_confirm_required": True,
    }
    assistant_response = {
        "success": True,
        "mode": "lesson_component_split",
        "assistant_message": (
            f"**我进入《{title}》的课时部分。**\n\n"
            "- 先给出“课时拆分骨架”，不是完整课时教案。\n"
            "- 右侧会按表格拆出课时目标、技法重点、材料使用、教师示范、学生任务、学习证据和可精修点。\n"
            "- 这不是重新生成大单元框架，仍是候选，确认前不会进入最终成果包。"
        ),
        "card_updates": [card_update],
        "last_candidate": candidate,
        "pending_candidate": deepcopy(candidate),
        "next_actions": [
            {"label": "精修第1课时", "action_id": "modify_last_candidate"},
            {"label": "生成学生任务单", "action_id": "generate_task_sheet_candidate"},
            {"label": "修改三课时安排", "action_id": "ask_which_field_to_edit"},
        ],
        "safety_check": deepcopy(RESPONSE_SAFETY),
    }
    trace.append(_trace("lesson_component_split", "completed", {"title": title, "planned_lessons": lessons}))
    return _wrap_runtime_response(
        teacher_message,
        {**observed_state, "topic": title, "current_task_object": task_object},
        intent_route,
        selected_action,
        guard,
        trace,
        assistant_response,
    )


def _field_edit_request_response(
    teacher_message: str,
    observed_state: dict[str, Any],
    runtime_state: dict[str, Any],
    intent_route: dict[str, Any],
    selected_action: dict[str, Any],
    guard: dict[str, Any],
    trace: list[dict[str, Any]],
) -> dict[str, Any]:
    previous = task_object_memory.build_memory_state(runtime_state).get("current_task_object") or {}
    task_object = task_object_memory.extract_task_object_from_message(
        teacher_message,
        intent_route.get("resolved_context") if isinstance(intent_route.get("resolved_context"), dict) else {},
        previous,
    )
    title = task_object.get("title") or observed_state.get("topic") or "当前候选"
    focus = task_object.get("field_focus") or ["大观念", "基本问题", "三课时安排"]
    assistant_response = {
        "success": True,
        "mode": "field_edit_request",
        "assistant_message": (
            f"**可以，我只处理《{title}》里的字段修改。**\n\n"
            f"- 当前可改：{'、'.join(focus)}。\n"
            "- 你告诉我先改哪一个字段，我会保留其他内容，不重生成整套框架。"
        ),
        "card_updates": [{
            "card_id": "field_edit_selector",
            "update_type": "preview_update",
            "teacher_title": "字段修改",
            "status": "preview",
            "candidate_text": f"可修改字段：{'、'.join(focus)}",
            "teacher_summary": "等待老师选择具体字段。",
            "impact_targets": focus,
            "requires_teacher_acceptance": True,
            "locked_target": False,
        }],
        "next_actions": [{"label": field, "action_id": "modify_last_candidate"} for field in focus],
        "safety_check": deepcopy(RESPONSE_SAFETY),
    }
    candidate = runtime_state.get("last_candidate") if isinstance(runtime_state.get("last_candidate"), dict) else {}
    if candidate:
        assistant_response["last_candidate"] = deepcopy(candidate)
        assistant_response["pending_candidate"] = deepcopy(runtime_state.get("pending_candidate") or candidate)
    trace.append(_trace("field_edit_request", "completed", {"title": title, "field_focus": focus}))
    return _wrap_runtime_response(
        teacher_message,
        {**observed_state, "topic": title, "current_task_object": task_object},
        intent_route,
        selected_action,
        guard,
        trace,
        assistant_response,
    )


def _reject_last_candidate_response(
    teacher_message: str,
    observed_state: dict[str, Any],
    runtime_state: dict[str, Any],
    intent_route: dict[str, Any],
    selected_action: dict[str, Any],
    guard: dict[str, Any],
    trace: list[dict[str, Any]],
) -> dict[str, Any]:
    candidate = deepcopy(_last_candidate_from_request({"runtime_state": runtime_state, **agent_state.state_to_context_payload(runtime_state)}))
    candidate_id = str(candidate.get("candidate_id") or "")
    title = candidate.get("topic") or observed_state.get("topic") or "当前候选"
    if candidate:
        candidate["status"] = "rejected"
        candidate["teacher_confirm_required"] = True
    assistant_response = {
        "success": True,
        "mode": "candidate_reject",
        "assistant_message": (
            f"**好的，这版《{title}》候选先不采用。**\n\n"
            "- 我已把它标记为不采用。\n"
            "- 之后你说“就这样写进去”时，不会误把这版放入预览。"
        ),
        "card_updates": [_candidate_rejected_card(title, candidate_id)],
        "last_candidate": candidate,
        "pending_candidate": deepcopy(candidate),
        "rejected_candidate_ids": [candidate_id] if candidate_id else [],
        "next_actions": [
            {"label": "重新生成一版", "action_id": "generate_unit_brief_candidate"},
            {"label": "修改方向", "action_id": "ask_which_field_to_edit"},
        ],
        "safety_check": deepcopy(RESPONSE_SAFETY),
    }
    trace.append(_trace("candidate_reject", "completed", {"candidate_id": candidate_id}))
    return _wrap_runtime_response(teacher_message, observed_state, intent_route, selected_action, guard, trace, assistant_response)


def _is_rejected_apply_block(intent_route: dict[str, Any], assistant_response: dict[str, Any], runtime_state: dict[str, Any]) -> bool:
    intent_id = str(((intent_route.get("intent") or {}).get("intent_id")) or "")
    missing = set(intent_route.get("missing_slots") or [])
    message = str(assistant_response.get("assistant_message") or "")
    last_candidate = runtime_state.get("last_candidate") if isinstance(runtime_state.get("last_candidate"), dict) else {}
    rejected_ids = set(runtime_state.get("rejected_candidate_ids") or [])
    candidate_id = str(last_candidate.get("candidate_id") or "")
    return (
        intent_id == "clarification_needed"
        and (
            "active_candidate" in missing
            or "标记为不采用" in message
            or (candidate_id and candidate_id in rejected_ids)
            or str(last_candidate.get("status") or "") == "rejected"
        )
    )


def _candidate_rejected_card(title: str, candidate_id: str = "") -> dict[str, Any]:
    return {
        "card_id": "candidate_reject_status",
        "update_type": "preview_update",
        "teacher_title": f"《{title or '当前任务'}》候选状态",
        "status": "preview",
        "candidate_text": "最近这版候选已标记为不采用。可以重新生成一版，或指定要修改的方向。",
        "teacher_summary": "候选已不采用，右侧预览不会把这版继续推进。",
        "impact_targets": ["当前候选", "本次备课预览"],
        "requires_teacher_acceptance": True,
        "locked_target": False,
        "candidate_id": candidate_id,
    }


def _content_payload_summary_lines(content_payload: dict[str, Any]) -> list[str]:
    payload = content_payload if isinstance(content_payload, dict) else {}
    lines: list[str] = []
    if payload.get("grade"):
        lines.append(f"年级：{payload.get('grade')}")
    if payload.get("title") or payload.get("topic"):
        lines.append(f"课题：{payload.get('title') or payload.get('topic')}")
    if payload.get("context_label"):
        lines.append(f"场景：{payload.get('context_label')}")
    if payload.get("materials"):
        lines.append(f"材料：{'、'.join(str(item) for item in payload.get('materials') or [])}")
    if payload.get("budget_constraint"):
        lines.append(f"预算：{payload.get('budget_constraint')}")
    if payload.get("negative_constraints"):
        lines.append(f"不要：{'、'.join(str(item) for item in payload.get('negative_constraints') or [])}")
    lesson_requirements = payload.get("lesson_requirements") if isinstance(payload.get("lesson_requirements"), list) else []
    if lesson_requirements:
        readable = []
        for item in lesson_requirements:
            if isinstance(item, dict):
                lesson_no = item.get("lesson_no")
                requirement = item.get("requirement")
                readable.append(f"第{lesson_no}课时：{requirement}" if lesson_no else str(requirement or ""))
            else:
                readable.append(str(item))
        lines.append(f"课时要求：{'；'.join(part for part in readable if part)}")
    if payload.get("technique_requirements"):
        lines.append(f"技法要求：{'、'.join(str(item) for item in payload.get('technique_requirements') or [])}")
    return lines


def _readable_lesson_requirements(value: Any) -> str:
    items = value if isinstance(value, list) else []
    parts: list[str] = []
    for item in items:
        if isinstance(item, dict):
            lesson_no = item.get("lesson_no")
            requirement = str(item.get("requirement") or "").strip()
            if requirement:
                parts.append(f"第{lesson_no}课时：{requirement}" if lesson_no else requirement)
        else:
            text = str(item or "").strip()
            if text:
                parts.append(text)
    return "；".join(parts)


def _lesson_requirement_map(value: Any) -> dict[int, str]:
    mapping: dict[int, str] = {}
    items = value if isinstance(value, list) else []
    for item in items:
        if not isinstance(item, dict):
            continue
        try:
            lesson_no = int(item.get("lesson_no"))
        except (TypeError, ValueError):
            continue
        requirement = str(item.get("requirement") or "").strip()
        if requirement and lesson_no not in mapping:
            mapping[lesson_no] = requirement
    return mapping


def _candidate_apply_blocked_card(runtime_state: dict[str, Any]) -> dict[str, Any]:
    task = runtime_state.get("current_task_object") if isinstance(runtime_state.get("current_task_object"), dict) else {}
    title = task.get("title") or runtime_state.get("current_topic") or runtime_state.get("topic") or "当前任务"
    return {
        "card_id": "candidate_apply_blocked",
        "update_type": "preview_update",
        "teacher_title": f"《{title}》候选状态",
        "status": "preview",
        "candidate_text": "当前没有可采纳候选。刚才那版已标记为不采用，不能直接放入预览。",
        "teacher_summary": "请重新生成一版，或指定另一版候选后再放入预览。",
        "impact_targets": ["当前候选", "本次备课预览"],
        "requires_teacher_acceptance": True,
        "locked_target": False,
    }


def _blocked_response(
    teacher_message: str,
    observed_state: dict[str, Any],
    intent_route: dict[str, Any],
    selected_action: dict[str, Any],
    guard: dict[str, Any],
    trace: list[dict[str, Any]],
) -> dict[str, Any]:
    assistant_response = {
        "success": True,
        "mode": "runtime_blocked",
        "execution_status": "blocked",
        "execution_success": False,
        "assistant_message": "**我先停一下。**\n\n- 这个请求可能越过当前备课预览边界。\n- 我不会执行保存、发布、评分、飞书同步或正式导出。\n- 你可以让我生成候选、继续修改，或进入字段追问。",
        "card_updates": [],
        "next_actions": [{"label": "继续生成候选", "action_id": "generate_candidate"}],
        "safety_check": deepcopy(RESPONSE_SAFETY),
    }
    return _wrap_runtime_response(teacher_message, observed_state, intent_route, selected_action, guard, trace, assistant_response)


def _select_action(decision: dict[str, Any]) -> dict[str, Any]:
    action_id = str(decision.get("next_action") or "no_generation_reply_only")
    if action_id == "ask_teacher_for_missing_slots":
        capability_action = "ask_clarifying_question"
    elif action_id == "no_generation_reply_only":
        capability_action = "reply_only"
    elif action_id in {"show_course_catalog_if_available", "ask_teacher_to_choose_topic", "ask_for_textbook_or_grade_plan"}:
        capability_action = action_id
    elif action_id == "acknowledge_feedback_and_explain":
        capability_action = "acknowledge_feedback_and_explain"
    elif action_id == "revise_current_candidate_using_teacher_content":
        capability_action = "revise_current_candidate_using_teacher_content"
    else:
        capability_action = action_id
    handler = {
        "apply_last_candidate_to_preview": "workbench_dry_run.apply_last_candidate",
        "ask_teacher_for_missing_slots": "workbench_dry_run.clarification",
        "show_course_catalog_if_available": "runtime_reply_only",
        "ask_teacher_to_choose_topic": "runtime_reply_only",
        "ask_for_textbook_or_grade_plan": "runtime_reply_only",
        "acknowledge_feedback_and_explain": "runtime_reply_only",
        "revise_current_candidate_using_teacher_content": "runtime_reply_only",
        "no_generation_reply_only": "runtime_reply_only",
        "reject_last_candidate": "runtime_candidate_reject",
        "update_task_object_memory": "runtime_task_object_memory_update",
        "split_lesson_components": "runtime_lesson_component_split",
        "ask_which_field_to_edit": "runtime_reply_only",
    }.get(action_id, "workbench_dry_run.ai_dry_run")
    requires_generation = action_id not in {
        "answer_from_current_context",
        "no_generation_reply_only",
        "ask_teacher_for_missing_slots",
        "show_course_catalog_if_available",
        "ask_teacher_to_choose_topic",
        "ask_for_textbook_or_grade_plan",
        "acknowledge_feedback_and_explain",
        "revise_current_candidate_using_teacher_content",
        "reject_last_candidate",
        "update_task_object_memory",
        "split_lesson_components",
        "ask_which_field_to_edit",
    }
    return {
        "action_id": capability_action,
        "router_next_action": action_id,
        "handler": handler,
        "requires_generation": requires_generation,
        "safety_class": "candidate_preview_only" if requires_generation else "reply_or_preview_only",
    }


def _runtime_guard(selected_action: dict[str, Any], intent_route: dict[str, Any]) -> dict[str, Any]:
    action_id = str(selected_action.get("action_id") or "")
    executor_status = capability_registry.get_action_executor_status(action_id)
    blocked: list[str] = []
    if action_id not in ALLOWED_RUNTIME_ACTIONS:
        blocked.append(action_id or "missing_action")
    if capability_registry.is_executor_status_blocked(executor_status):
        blocked.append(f"executor_status:{executor_status}")
    combined = f"{action_id} {intent_route.get('teacher_reply') or ''}".lower()
    for action in FORBIDDEN_ACTIONS:
        if action.lower() in combined:
            blocked.append(action)
    for term in ["已保存", "已写入", "已评分", "已发布", "已导出", "同步飞书"]:
        if term in str(intent_route.get("teacher_reply") or ""):
            blocked.append(term)
    return {
        "accepted": not blocked,
        "blocked_actions": blocked,
        "teacher_review_required": True,
        "candidate_only": True,
        "executor_status": executor_status,
        "coverage_guard_version": "067E1_runtime_guard_executor_status_v1",
        "runtime_version": RUNTIME_VERSION,
    }


def _enrich_payload_for_dispatch(request: dict[str, Any], intent_route: dict[str, Any], runtime_state: dict[str, Any]) -> dict[str, Any]:
    payload = deepcopy(request)
    candidate = _last_candidate_from_request(payload) or (runtime_state.get("last_candidate") if isinstance(runtime_state.get("last_candidate"), dict) else {})
    payload["runtime_version"] = RUNTIME_VERSION
    payload["runtime_state"] = deepcopy(runtime_state)
    payload["session_id"] = str(payload.get("session_id") or runtime_state.get("session_id") or "wb_workbench_default_session")
    payload["forbidden_actions"] = list({*(payload.get("forbidden_actions") or []), "direct_write", "overwrite_content", "bypass_teacher_review"})
    payload["safety_flags"] = {
        "direct_write_allowed": False,
        "overwrite_content_allowed": False,
        "teacher_review_required": True,
        "feishu_write_allowed": False,
        "formal_scoring_allowed": False,
        "classroom_app_connect_allowed": False,
        "student_submit_connect_allowed": False,
        "real_download_allowed": False,
    }
    payload["intent_route_decision"] = deepcopy(intent_route)
    payload["route_source"] = "backend_runtime_router"
    payload["canonical_route_context"] = deepcopy(intent_route.get("canonical_route_context") or {})
    payload["teacher_input_analysis"] = deepcopy(intent_route.get("teacher_input_analysis") or payload.get("teacher_input_analysis") or {})
    payload["current_context"] = {
        **(payload.get("current_context") if isinstance(payload.get("current_context"), dict) else {}),
        "topic": runtime_state.get("current_topic") or runtime_state.get("topic") or "",
        "grade": runtime_state.get("grade") or "",
        "subject": runtime_state.get("subject") or "美术",
        "design_scope": runtime_state.get("design_scope") or "unknown",
        "planned_lessons": runtime_state.get("planned_lessons"),
        "field_question_state": deepcopy(runtime_state.get("field_question_state") or {}),
        "last_candidate": deepcopy(candidate),
        "pending_candidate": deepcopy(candidate),
        "current_task_object": deepcopy(runtime_state.get("current_task_object") or {}),
    }
    payload["last_candidate"] = deepcopy(candidate)
    payload["pending_candidate"] = deepcopy(candidate)
    payload["current_task_object"] = deepcopy(runtime_state.get("current_task_object") or {})
    if intent_route.get("context_policy"):
        payload["context_policy"] = intent_route.get("context_policy")
    return payload


def _canonical_route_context(intent_route: dict[str, Any], observed_state: dict[str, Any]) -> dict[str, Any]:
    canonical = intent_route.get("canonical_route_context") if isinstance(intent_route.get("canonical_route_context"), dict) else {}
    if canonical:
        return deepcopy(canonical)
    intent = intent_route.get("intent") if isinstance(intent_route.get("intent"), dict) else {}
    return {
        "source": "backend_runtime_router",
        "source_version": RUNTIME_VERSION,
        "route_source": "backend_runtime_router",
        "intent_id": intent.get("intent_id") or "",
        "route_id": intent_route.get("route_id") or "",
        "next_action": intent_route.get("next_action") or "",
        "context_policy": intent_route.get("context_policy") or "",
        "entities": deepcopy(intent_route.get("entities") or {}),
        "missing_slots": list(intent_route.get("missing_slots") or []),
        "resolved_context": deepcopy(intent_route.get("resolved_context") or {}),
        "updated_context": deepcopy(intent_route.get("updated_context") or {}),
        "observed_state": deepcopy(observed_state or {}),
        "teacher_review_required": True,
        "client_hint_used_as_fact": False,
    }


def _request_with_runtime_context(request: dict[str, Any], runtime_state: dict[str, Any]) -> dict[str, Any]:
    payload = deepcopy(request)
    state_context = agent_state.state_to_context_payload(runtime_state)
    current_context = payload.get("current_context") if isinstance(payload.get("current_context"), dict) else {}
    payload["current_context"] = {
        **state_context.get("current_context", {}),
        **current_context,
    }
    if runtime_state.get("current_task_object"):
        payload["current_context"]["current_task_object"] = deepcopy(runtime_state.get("current_task_object") or {})
        payload["current_task_object"] = deepcopy(runtime_state.get("current_task_object") or {})
    for key in ["last_candidate", "pending_candidate"]:
        if not isinstance(payload.get(key), dict) or not payload.get(key):
            payload[key] = deepcopy(state_context.get(key) or {})
    return payload


def _observe_state(payload: dict[str, Any]) -> dict[str, Any]:
    return agent_state.observe_state(payload)


def _context_from_assistant_response(response: dict[str, Any]) -> dict[str, Any]:
    candidate = response.get("last_candidate") if isinstance(response.get("last_candidate"), dict) else {}
    if not candidate:
        return {}
    return {
        "current_context": {
            "topic": candidate.get("topic"),
            "grade": candidate.get("grade"),
            "subject": candidate.get("subject"),
            "design_scope": candidate.get("design_scope"),
            "planned_lessons": candidate.get("planned_lessons"),
            "last_candidate": deepcopy(candidate),
            "pending_candidate": deepcopy(candidate),
        },
        "last_candidate": deepcopy(candidate),
        "pending_candidate": deepcopy(candidate),
    }


def _looks_like_context_probe(text: str) -> bool:
    compact = str(text or "").replace(" ", "")
    if not compact:
        return False
    if _looks_like_candidate_apply(compact):
        return False
    if set(compact) <= {"?", "？"}:
        return True
    return any(key in compact for key in [
        "能读到",
        "读取到",
        "看得到",
        "看到上面",
        "知道刚才",
        "上面的内容",
        "前面的内容",
        "刚才的内容",
        "上下文",
        "候选在哪里",
        "候选在哪",
        "怎么没生成",
        "怎么没有生成",
        "没生成",
        "没有生成",
        "怎么没显示",
        "怎么没有显示",
        "没显示",
        "没有显示",
        "怎么又变成默认",
        "变成默认",
    ])


def _looks_like_unit_next_step_request(text: str, runtime_state: dict[str, Any]) -> bool:
    compact = str(text or "").replace(" ", "")
    if not compact:
        return False
    if not any(key in compact for key in ["下一步", "接下来", "然后呢", "好了", "下一阶段", "后面怎么做"]):
        return False
    candidate = runtime_state.get("last_candidate") if isinstance(runtime_state.get("last_candidate"), dict) else {}
    return (
        runtime_state.get("design_scope") == "unit"
        or candidate.get("candidate_type") == "unit_brief_candidate"
        or "大单元" in compact
    )


def _field_name_from_probe(text: str) -> str:
    compact = str(text or "").replace(" ", "")
    for field in ["大观念", "基本问题", "表现性任务", "三课时安排", "学习证据", "评价建议", "单元主题"]:
        if field in compact:
            return field
    return ""


def _candidate_with_repaired_field_rows(candidate: dict[str, Any], applied: bool = True) -> dict[str, Any]:
    fixed = deepcopy(candidate) if isinstance(candidate, dict) else {}
    if fixed.get("candidate_type") != "unit_brief_candidate":
        return fixed
    candidate_text = str(fixed.get("candidate_text") or ((fixed.get("card_update_payload") or {}).get("candidate_text")) or "")
    if not candidate_text:
        return fixed
    update = deepcopy(fixed.get("card_update_payload") or {})
    update["field_rows"] = context_switch.unit_field_rows_from_text(candidate_text, applied=applied)
    update.setdefault("candidate_text", candidate_text)
    update.setdefault("card_id", "unit_brief_candidate")
    update.setdefault("update_type", "preview_update")
    update.setdefault("status", "preview")
    update.setdefault("requires_teacher_acceptance", True)
    update.setdefault("locked_target", False)
    fixed["card_update_payload"] = update
    return fixed


def _field_value_from_update(update: dict[str, Any], field_name: str) -> str:
    for row in update.get("field_rows") or []:
        if isinstance(row, dict) and row.get("field") == field_name:
            return str(row.get("value") or row.get("summary") or "").strip()
    return ""


def _looks_like_candidate_apply(text: str) -> bool:
    compact = str(text or "").replace(" ", "")
    return any(key in compact for key in [
        "写进去",
        "写入",
        "再次写入",
        "重新写入",
        "放进卡片",
        "放入卡片",
        "写进卡片",
        "写入卡片",
        "写到卡片",
        "写到右侧",
        "放到右边",
        "把上面的内容写进卡片",
        "把前面的内容写进卡片",
        "把前面足球之光的内容写进卡片",
        "把刚才的内容放进去",
        "把上面的内容放进去",
        "把前面的内容放进去",
        "就用这个",
        "按这个来",
        "采纳这个",
    ])


def _looks_like_field_start(text: str) -> bool:
    compact = str(text or "").replace(" ", "")
    return (
        "字段追问" in compact
        or "官方字段" in compact
        or "关键字段" in compact
        or "确认字段" in compact
        or "字段确认" in compact
        or ("色彩的碰撞" in compact and "追问" in compact)
    )


def _looks_like_field_skip(text: str, runtime_state: dict[str, Any]) -> bool:
    compact = str(text or "").replace(" ", "")
    field_state = runtime_state.get("field_question_state") if isinstance(runtime_state.get("field_question_state"), dict) else {}
    active = bool(field_state.get("active")) or "支架" in compact
    return active and any(key in compact for key in ["跳过", "先跳过", "暂时不填", "不知道怎么填"])


def _looks_like_field_answer(text: str, runtime_state: dict[str, Any]) -> bool:
    field_state = runtime_state.get("field_question_state") if isinstance(runtime_state.get("field_question_state"), dict) else {}
    return bool(field_state.get("active")) and bool(str(text or "").strip())


def _topic_from_message(text: str) -> str:
    match = str(text or "").strip()
    bracket = __import__("re").search(r"《([^》]{2,40})》", match)
    return bracket.group(1) if bracket else ""


def _last_candidate_from_request(payload: dict[str, Any]) -> dict[str, Any]:
    current_context = payload.get("current_context") if isinstance(payload.get("current_context"), dict) else {}
    runtime_state = payload.get("runtime_state") if isinstance(payload.get("runtime_state"), dict) else {}
    for value in [
        payload.get("last_candidate"),
        payload.get("pending_candidate"),
        runtime_state.get("last_candidate"),
        runtime_state.get("pending_candidate"),
        current_context.get("last_candidate"),
        current_context.get("pending_candidate"),
    ]:
        if isinstance(value, dict) and value:
            return deepcopy(value)
    return {}


def _session_integrity_check(request: dict[str, Any], runtime_state: dict[str, Any]) -> dict[str, Any]:
    incoming = request.get("runtime_state") if isinstance(request.get("runtime_state"), dict) else {}
    request_session_id = str(request.get("session_id") or "").strip()
    incoming_session_id = str(incoming.get("session_id") or "").strip()
    resolved_session_id = str(runtime_state.get("session_id") or "").strip()
    request_browser_id = str(request.get("browser_session_id") or "").strip()
    incoming_browser_id = str(incoming.get("browser_session_id") or "").strip()
    resolved_browser_id = str(runtime_state.get("browser_session_id") or "").strip()
    warnings: list[str] = []
    if not request_session_id and not incoming_session_id:
        warnings.append("missing_session_id")
    if request_session_id and incoming_session_id and request_session_id != incoming_session_id:
        warnings.append("request_runtime_session_mismatch")
    if request_browser_id and incoming_browser_id and request_browser_id != incoming_browser_id:
        warnings.append("browser_session_mismatch")
    if request_browser_id and resolved_browser_id and request_browser_id != resolved_browser_id:
        warnings.append("resolved_browser_session_mismatch")
    return {
        "ok": not warnings,
        "warnings": warnings,
        "request_session_id": request_session_id,
        "runtime_state_session_id": incoming_session_id,
        "resolved_session_id": resolved_session_id,
        "request_browser_session_id": request_browser_id,
        "runtime_state_browser_session_id": incoming_browser_id,
        "resolved_browser_session_id": resolved_browser_id,
        "safety_flags_kept_false": True,
        "write_capability_changed": False,
    }


def _sanitize_runtime_response(response: dict[str, Any]) -> dict[str, Any]:
    response["safety_flags"] = deepcopy(FALSE_SAFETY_FLAGS)
    response["content_written"] = False
    response["formal_content_kept"] = True
    return response


def _assistant_message_with_assumption(message: str, intent_route: dict[str, Any]) -> str:
    assumption = str(intent_route.get("assumption_text") or "").strip()
    if not assumption:
        return message
    if assumption in message:
        return message
    suffix = "确认前不会进入最终成果包。"
    if suffix in assumption:
        prefix = assumption
    else:
        prefix = f"{assumption}\n\n确认前不会进入最终成果包。"
    if not message:
        return prefix
    return f"{prefix}\n\n{message}"


def _teacher_visible_status(state: dict[str, Any], selected_action: dict[str, Any]) -> str:
    task_object = state.get("current_task_object") if isinstance(state.get("current_task_object"), dict) else {}
    topic = task_object.get("title") or state.get("current_topic") or state.get("topic") or "当前备课"
    action = selected_action.get("action_id") or "reply_only"
    if action == "ask_clarifying_question":
        return "正在确认备课信息"
    if action == "apply_last_candidate_to_preview":
        return f"《{topic}》已放入本次备课预览，待最终确认"
    if action == "start_official_field_question_flow":
        return f"《{topic}》字段追问已开始"
    if action == "skip_official_field_with_fallback":
        return "当前字段已先用基础候选占位"
    if action in {"show_course_catalog_if_available", "ask_teacher_to_choose_topic", "ask_for_textbook_or_grade_plan"}:
        return "正在确认要查看目录还是进入备课"
    if action == "acknowledge_feedback_and_explain":
        return "已收到对占位感或模板感的反馈，暂不继续生成候选"
    if action == "revise_current_candidate_using_teacher_content":
        return "已收到反馈，并保留老师补充的信息，暂不继续生成候选"
    if action == "update_task_object_memory":
        return f"《{topic}》任务信息已更新，待继续确认"
    if action == "split_lesson_components":
        return f"正在拆分《{topic}》课时组件"
    if action == "ask_which_field_to_edit":
        return f"正在确认要修改《{topic}》的哪个字段"
    if action == "reject_last_candidate":
        return f"《{topic}》最近候选已标记为不采用"
    return f"正在处理《{topic}》"


def _trace(phase: str, status: str, detail: dict[str, Any]) -> dict[str, Any]:
    return {
        "phase": phase,
        "status": status,
        "detail": deepcopy(detail),
        "at": datetime.now(timezone.utc).isoformat(),
    }


def _turn_id(observed_state: dict[str, Any], teacher_message: str) -> str:
    session = str(observed_state.get("session_id") or "wb")
    return f"{session}_{abs(hash((teacher_message, observed_state.get('topic')))) % 1000000:06d}"


def _stage_for(design_scope: str, has_candidate: bool) -> str:
    if has_candidate:
        return "candidate_review"
    if design_scope == "unit":
        return "unit_brief"
    if design_scope == "semester":
        return "semester_plan"
    if design_scope == "lesson":
        return "lesson_brief"
    return "intent_routing"


def _scope_text(observed_state: dict[str, Any]) -> str:
    design_scope = str(observed_state.get("design_scope") or "unknown")
    lessons = observed_state.get("planned_lessons")
    if design_scope == "unit":
        return f"{lessons}课时大单元" if lessons else "大单元"
    if design_scope == "semester":
        return "学期规划"
    if design_scope == "lesson":
        return "单课"
    return "备课候选"


def _first_text(*values: Any) -> str:
    for value in values:
        text = str(value or "").strip()
        if text:
            return text
    return ""


def _first_number(*values: Any) -> int | None:
    for value in values:
        if value in (None, ""):
            continue
        try:
            number = int(value)
        except (TypeError, ValueError):
            continue
        if number > 0:
            return number
    return None
