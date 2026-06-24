from __future__ import annotations

import hashlib
import json
import time
from typing import Any

import httpx
from sqlalchemy import update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.entities import ModelCall, SessionStatus
from app.services.prompts import SYSTEM_PROMPT, build_user_prompt, prompt_version_for

ERROR_AUTH = "MODEL_AUTH_FAILED"
ERROR_PROVIDER = "MODEL_PROVIDER_ERROR"
ERROR_TIMEOUT = "MODEL_TIMEOUT"


class ModelGateway:
    def __init__(self, db: Session):
        self.db = db
        self.settings = get_settings()

    async def complete_json(self, purpose: str, payload: dict[str, Any]) -> dict[str, Any]:
        connection_context = self._connection_context(payload)
        billing = self._reserve_budget(purpose, payload)
        if self.settings.use_mock_model and connection_context is None:
            started = time.monotonic()
            result = self._mock_response(purpose, payload)
            self._record(purpose, True, int((time.monotonic() - started) * 1000), payload, result, billing=billing)
            return result
        if connection_context is not None and connection_context["provider_type"] == "anthropic":
            return await self._anthropic_json(purpose, payload, connection_context, billing)
        return await self._openai_compatible_json(purpose, payload, billing)

    async def _openai_compatible_json(
        self, purpose: str, payload: dict[str, Any], billing: dict[str, Any]
    ) -> dict[str, Any]:
        started = time.monotonic()
        connection_context = self._connection_context(payload)
        base_url = str(self.settings.openai_base_url).rstrip("/") if self.settings.openai_base_url else None
        api_key = self.settings.openai_api_key
        model = self.settings.openai_model
        if connection_context is not None:
            base_url = connection_context["base_url"]
            api_key = connection_context["api_key"]
            model = connection_context["model"]
        if not base_url or not api_key:
            raise RuntimeError("MODEL_CONNECTION_REQUIRED")
        body = {
            "model": model,
            "response_format": {"type": "json_object"},
            "messages": [
                {
                    "role": "system",
                    "content": SYSTEM_PROMPT,
                },
                {"role": "user", "content": self._build_user_prompt(purpose, payload)},
            ],
        }
        try:
            async with httpx.AsyncClient(timeout=self._timeout_seconds(purpose)) as client:
                response = await client.post(
                    f"{base_url}/chat/completions",
                    headers={"Authorization": f"Bearer {api_key}"},
                    json=body,
                )
                response.raise_for_status()
                data = response.json()
            content = data["choices"][0]["message"]["content"]
            result = self._normalize_result(purpose, payload, json.loads(self._extract_json_text(content)))
            self._record(purpose, True, int((time.monotonic() - started) * 1000), payload, result, billing=billing)
            return result
        except Exception as exc:
            error_code = self._provider_error_code(exc)
            self._record(purpose, False, int((time.monotonic() - started) * 1000), payload, {}, error_code, billing=billing)
            if self._can_fallback_to_local(purpose, error_code):
                return self._mock_response(purpose, payload)
            if connection_context is not None:
                raise RuntimeError(error_code) from exc
            return self._mock_response(purpose, payload)

    async def _anthropic_json(
        self,
        purpose: str,
        payload: dict[str, Any],
        connection_context: dict[str, str],
        billing: dict[str, Any],
    ) -> dict[str, Any]:
        started = time.monotonic()
        body = {
            "model": connection_context["model"],
            "max_tokens": 1600,
            "system": SYSTEM_PROMPT,
            "messages": [{"role": "user", "content": self._build_user_prompt(purpose, payload)}],
        }
        try:
            async with httpx.AsyncClient(timeout=self._timeout_seconds(purpose)) as client:
                response = await client.post(
                    f"{connection_context['base_url']}/messages",
                    headers={
                        "x-api-key": connection_context["api_key"],
                        "anthropic-version": "2023-06-01",
                        "content-type": "application/json",
                    },
                    json=body,
                )
                response.raise_for_status()
                data = response.json()
            content_blocks = data.get("content", [])
            content = ""
            if content_blocks and isinstance(content_blocks[0], dict):
                content = str(content_blocks[0].get("text", ""))
            result = self._normalize_result(purpose, payload, json.loads(self._extract_json_text(content)))
            self._record(purpose, True, int((time.monotonic() - started) * 1000), payload, result, billing=billing)
            return result
        except Exception as exc:
            error_code = self._provider_error_code(exc)
            self._record(purpose, False, int((time.monotonic() - started) * 1000), payload, {}, error_code, billing=billing)
            if self._can_fallback_to_local(purpose, error_code):
                return self._mock_response(purpose, payload)
            raise RuntimeError(error_code) from exc

    def _can_fallback_to_local(self, purpose: str, error_code: str) -> bool:
        return purpose in {"agent_statement", "vote"} and error_code in {ERROR_PROVIDER, ERROR_TIMEOUT}

    def _timeout_seconds(self, purpose: str) -> int:
        if purpose in {"agent_statement", "vote"}:
            return min(self.settings.model_timeout_seconds, 8)
        return self.settings.model_timeout_seconds

    def _connection_context(self, payload: dict[str, Any]) -> dict[str, str] | None:
        session_id = payload.get("session_id")
        if not session_id:
            return None
        from sqlalchemy import select

        from app.models.entities import ModelConnection, ParliamentSession
        from app.services.keyring import decrypt_secret

        session = self.db.get(ParliamentSession, session_id)
        if session is None or not session.model_connection_id:
            return None
        connection = self.db.execute(
            select(ModelConnection).where(
                ModelConnection.id == session.model_connection_id,
                ModelConnection.organization_id == session.organization_id,
                ModelConnection.deleted_at.is_(None),
            )
        ).scalar_one_or_none()
        if connection is None or connection.status not in {"active", "untested"}:
            raise RuntimeError("MODEL_CONNECTION_UNAVAILABLE")
        agent = payload.get("agent") or {}
        chosen_model = session.chair_model_id if agent.get("camp") == "chair" else session.delegate_model_id
        return {
            "base_url": connection.base_url.rstrip("/"),
            "api_key": decrypt_secret(connection.encrypted_api_key),
            "model": chosen_model or connection.default_model_id or self.settings.openai_model,
            "provider_type": connection.provider_type,
        }

    def _extract_json_text(self, content: str) -> str:
        stripped = content.strip()
        if stripped.startswith("```"):
            stripped = stripped.strip("`")
            if stripped.startswith("json"):
                stripped = stripped[4:]
        start = stripped.find("{")
        end = stripped.rfind("}")
        if start >= 0 and end >= start:
            return stripped[start : end + 1]
        return stripped

    def _provider_error_code(self, exc: Exception) -> str:
        if isinstance(exc, httpx.TimeoutException):
            return ERROR_TIMEOUT
        if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in {401, 403}:
            return ERROR_AUTH
        return ERROR_PROVIDER

    def _build_user_prompt(self, purpose: str, payload: dict[str, Any]) -> str:
        return build_user_prompt(purpose, payload)

    def _normalize_result(self, purpose: str, payload: dict[str, Any], result: Any) -> dict[str, Any]:
        if not isinstance(result, dict):
            raise RuntimeError("MODEL_SCHEMA_ERROR: model did not return a JSON object")
        if purpose == "frame_motion":
            question = str(payload.get("question") or "").strip()
            motion = str(result.get("motion") or result.get("standard_motion") or result.get("proposal") or "").strip()
            if not motion and question:
                raise RuntimeError("MODEL_SCHEMA_ERROR: missing motion")
            normalized = {
                "motion": motion,
                "decision_goal": str(result.get("decision_goal") or result.get("goal") or "形成可投票、可追溯的执行判断"),
                "known_facts": self._string_list(result.get("known_facts")),
                "assumptions": self._string_list(result.get("assumptions")),
                "unknowns": self._string_list(result.get("unknowns")),
                "stakeholders": self._string_list(result.get("stakeholders")),
                "risks": self._string_list(result.get("risks")),
                "success_criteria": self._string_list(result.get("success_criteria")),
                "failure_criteria": self._string_list(result.get("failure_criteria")),
                "complexity": str(result.get("complexity") or "medium"),
            }
            if not normalized["known_facts"]:
                normalized["known_facts"] = ["用户已提出需要议会讨论的复杂问题"]
            if not normalized["assumptions"]:
                normalized["assumptions"] = ["当前信息不足时，代理必须显式标记不确定性"]
            if not normalized["unknowns"]:
                normalized["unknowns"] = ["预算、时间、组织约束和外部环境仍需核实"]
            if not normalized["stakeholders"]:
                normalized["stakeholders"] = ["决策者", "执行团队", "受影响用户或客户"]
            if not normalized["risks"]:
                normalized["risks"] = ["信息不足", "机会成本", "执行偏差"]
            if not normalized["success_criteria"]:
                normalized["success_criteria"] = ["结论可行动", "风险可追溯", "少数派意见被保留"]
            if not normalized["failure_criteria"]:
                normalized["failure_criteria"] = ["结论无法验证", "关键风险被忽略"]
            return normalized
        if purpose == "generate_roster":
            personas = result.get("personas")
            if not isinstance(personas, list):
                personas = []
            normalized_personas = []
            for item in personas[: self._clamp_int(payload.get("agent_count"), 0, 50, 0)]:
                if not isinstance(item, dict):
                    continue
                normalized_personas.append(
                    {
                        "name": str(item.get("name") or "").strip(),
                        "title": str(item.get("title") or "").strip(),
                        "domain": str(item.get("domain") or "").strip(),
                        "stakeholder": str(item.get("stakeholder") or "").strip(),
                        "objective": str(item.get("objective") or "").strip(),
                        "risk_preference": str(item.get("risk_preference") or "").strip(),
                        "evidence_standard": str(item.get("evidence_standard") or "").strip(),
                        "decision_metric": str(item.get("decision_metric") or "").strip(),
                        "default_suspicion": str(item.get("default_suspicion") or "").strip(),
                        "time_horizon": str(item.get("time_horizon") or "").strip(),
                        "reversal_condition": str(item.get("reversal_condition") or "").strip(),
                        "evidence_scope": str(item.get("evidence_scope") or "").strip(),
                        "debate_duty": str(item.get("debate_duty") or "").strip(),
                        "distinct_reason": str(item.get("distinct_reason") or "").strip(),
                        "skill": str(item.get("skill") or "").strip(),
                        "generation_source": "model",
                    }
                )
            return {
                "personas": normalized_personas,
                "diversity_review": str(result.get("diversity_review") or ""),
            }
        if purpose == "regenerate_persona":
            persona = result.get("persona")
            if not isinstance(persona, dict):
                persona = {}
            return {
                "persona": {
                    "name": str(persona.get("name") or "").strip(),
                    "title": str(persona.get("title") or "").strip(),
                    "domain": str(persona.get("domain") or "").strip(),
                    "stakeholder": str(persona.get("stakeholder") or "").strip(),
                    "objective": str(persona.get("objective") or "").strip(),
                    "risk_preference": str(persona.get("risk_preference") or "").strip(),
                    "evidence_standard": str(persona.get("evidence_standard") or "").strip(),
                    "decision_metric": str(persona.get("decision_metric") or "").strip(),
                    "default_suspicion": str(persona.get("default_suspicion") or "").strip(),
                    "time_horizon": str(persona.get("time_horizon") or "").strip(),
                    "reversal_condition": str(persona.get("reversal_condition") or "").strip(),
                    "evidence_scope": str(persona.get("evidence_scope") or "").strip(),
                    "debate_duty": str(persona.get("debate_duty") or "").strip(),
                    "distinct_reason": str(persona.get("distinct_reason") or "").strip(),
                    "skill": str(persona.get("skill") or "").strip(),
                    "generation_source": "model_regenerate",
                }
            }
        if purpose == "agent_statement":
            agent = payload.get("agent") if isinstance(payload.get("agent"), dict) else {}
            arguments = result.get("arguments")
            if not isinstance(arguments, list) or not arguments:
                arguments = [{"claim": result.get("main_claim") or "需要围绕议案补充可验证依据", "basis": "议案和背景资料", "certainty": 60}]
            normalized_arguments = []
            for item in arguments[:3]:
                if isinstance(item, dict):
                    normalized_arguments.append(
                        {
                            "claim": str(item.get("claim") or "需要补充论点"),
                            "basis": str(item.get("basis") or "议案和背景资料"),
                            "certainty": self._clamp_int(item.get("certainty"), 0, 100, 60),
                        }
                    )
            return {
                "position": self._position(result.get("position"), str(agent.get("camp") or "")),
                "main_claim": str(result.get("main_claim") or normalized_arguments[0]["claim"]),
                "arguments": normalized_arguments,
                "rebuttal": str(result.get("rebuttal") or "对方观点需要通过证据和执行条件继续检验。"),
                "discussion_response": str(
                    result.get("discussion_response")
                    or result.get("rebuttal")
                    or self._default_discussion_response(payload)
                ),
                "referenced_agents": self._string_list(result.get("referenced_agents")),
                "accepted_opposing_points": (
                    self._string_list(result.get("accepted_opposing_points"))
                    or self._default_peer_points(payload, "accepted")
                ),
                "rejected_opposing_points": (
                    self._string_list(result.get("rejected_opposing_points"))
                    or self._default_peer_points(payload, "rejected")
                ),
                "referenced_evidence_codes": self._valid_evidence_codes(payload, result.get("referenced_evidence_codes")),
                "assumptions": self._string_list(result.get("assumptions")) or ["当前资料基本准确"],
                "questions_for_opponents": self._string_list(result.get("questions_for_opponents")) or ["哪一项证据会改变你的结论？"],
                "stance_changed": bool(result.get("stance_changed", False)),
                "confidence": self._clamp_int(result.get("confidence"), 0, 100, 60),
            }
        if purpose == "vote":
            vote = str(result.get("vote") or "").lower()
            if vote not in {"support", "oppose"}:
                vote = "support"
            return {
                "vote": vote,
                "confidence": self._clamp_int(result.get("confidence"), 0, 100, 60),
                "top_reasons": (self._string_list(result.get("top_reasons")) or ["议案条件和风险已被记录"])[:3],
                "largest_uncertainty": str(result.get("largest_uncertainty") or "外部环境变化可能改变判断"),
                "conditions_to_reverse_vote": self._string_list(result.get("conditions_to_reverse_vote")) or ["新增高可信证据推翻核心假设"],
            }
        return result

    def _string_list(self, value: Any) -> list[str]:
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        if isinstance(value, str) and value.strip():
            return [value.strip()]
        return []

    def _valid_evidence_codes(self, payload: dict[str, Any], value: Any) -> list[str]:
        available = {
            str(item.get("evidence_code"))
            for item in payload.get("evidence", [])
            if isinstance(item, dict) and item.get("evidence_code")
        }
        return [code for code in self._string_list(value) if code in available]

    def _clamp_int(self, value: Any, minimum: int, maximum: int, default: int) -> int:
        try:
            number = int(value)
        except (TypeError, ValueError):
            number = default
        return max(minimum, min(maximum, number))

    def _position(self, value: Any, camp: str) -> str:
        position = str(value or "").lower()
        if position in {"support", "oppose", "neutral"}:
            return position
        if camp == "support":
            return "support"
        if camp == "opposition":
            return "oppose"
        return "neutral"

    def _default_discussion_response(self, payload: dict[str, Any]) -> str:
        peers = payload.get("peer_statements")
        if isinstance(peers, list) and peers:
            first = peers[0] if isinstance(peers[0], dict) else {}
            name = first.get("agent_name") or first.get("agent_id") or "其他代理"
            claim = first.get("main_claim") or "对方观点"
            return f"我回应{name}的观点：{claim}。该观点需要结合我的职责继续检验。"
        return "本阶段尚无其他代理观点可回应，因此先保留独立判断。"

    def _default_peer_points(self, payload: dict[str, Any], mode: str) -> list[str]:
        peers = payload.get("peer_statements")
        if not isinstance(peers, list) or not peers:
            return []
        first = peers[0] if isinstance(peers[0], dict) else {}
        claim = str(first.get("main_claim") or "对方观点").strip()
        if mode == "accepted":
            return [f"接受其提醒需要检验：{claim}"]
        return [f"暂不接受其结论外推，仍需证据证明：{claim}"]

    def _reserve_budget(self, purpose: str, payload: dict[str, Any]) -> dict[str, Any]:
        session_id = payload.get("session_id")
        key = self._billing_key(purpose, payload)
        estimated_cents = self._estimated_cost_cents(payload, {})
        billing = {
            "session_id": session_id,
            "idempotency_key": key,
            "reserved_cents": estimated_cents,
            "billable": False,
        }
        if not session_id:
            return billing
        from app.models.entities import ParliamentSession

        existing = self.db.query(ModelCall).filter(ModelCall.idempotency_key == key).first()
        if existing is not None:
            return billing
        session = self.db.get(ParliamentSession, session_id)
        if session is None:
            return billing
        reserved = self.db.execute(
            update(ParliamentSession)
            .where(
                ParliamentSession.id == session_id,
                ParliamentSession.spent_cents + estimated_cents <= ParliamentSession.budget_cents,
            )
            .values(spent_cents=ParliamentSession.spent_cents + estimated_cents)
        )
        if reserved.rowcount != 1:
            self.db.refresh(session)
            session.previous_status = session.status.value
            session.status = SessionStatus.PAUSED
            self.db.commit()
            raise RuntimeError("BUDGET_EXHAUSTED")
        self.db.add(
            ModelCall(
                session_id=session_id,
                organization_id=session.organization_id,
                purpose=purpose,
                model="mock" if self.settings.use_mock_model else self.settings.openai_model,
                prompt_version=prompt_version_for(purpose),
                prompt_tokens=0,
                completion_tokens=0,
                latency_ms=0,
                cost_cents=0,
                reserved_cents=estimated_cents,
                success=False,
                idempotency_key=key,
                context_snapshot_id=payload.get("context_snapshot_id"),
                context_hash=payload.get("context_hash"),
                error="BUDGET_RESERVED",
            )
        )
        self.db.commit()
        billing["billable"] = True
        return billing

    def _billing_key(self, purpose: str, payload: dict[str, Any]) -> str:
        session_id = payload.get("session_id") or "global"
        source = (
            payload.get("context_snapshot_id")
            or payload.get("idempotency_key")
            or hashlib.sha256(json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")).hexdigest()
        )
        return f"{session_id}:{purpose}:{source}"[:160]

    def _estimated_cost_cents(self, payload: dict[str, Any], result: dict[str, Any]) -> int:
        approx_prompt = len(str(payload)) // 4
        approx_completion = len(str(result)) // 4
        return max(1, (approx_prompt + approx_completion) // 2500)

    def _record(
        self,
        purpose: str,
        success: bool,
        latency_ms: int,
        payload: dict[str, Any],
        result: dict[str, Any],
        error: str | None = None,
        billing: dict[str, Any] | None = None,
    ) -> None:
        approx_prompt = len(str(payload)) // 4
        approx_completion = len(str(result)) // 4
        cost_cents = self._estimated_cost_cents(payload, result) if success else 0
        billing = billing or {
            "idempotency_key": self._billing_key(purpose, payload),
            "reserved_cents": cost_cents,
            "billable": False,
        }
        existing = self.db.query(ModelCall).filter(ModelCall.idempotency_key == billing["idempotency_key"]).first()
        if existing is not None:
            if existing.error == "BUDGET_RESERVED":
                existing.purpose = purpose
                existing.model = "mock" if self.settings.use_mock_model else self.settings.openai_model
                existing.prompt_version = prompt_version_for(purpose)
                existing.prompt_tokens = approx_prompt
                existing.completion_tokens = approx_completion
                existing.latency_ms = latency_ms
                existing.cost_cents = cost_cents
                existing.success = success
                existing.context_snapshot_id = payload.get("context_snapshot_id")
                existing.context_hash = payload.get("context_hash")
                existing.error = error
                if billing.get("billable") and payload.get("session_id"):
                    from app.models.entities import ParliamentSession

                    session = self.db.get(ParliamentSession, payload["session_id"])
                    if session is not None:
                        session.spent_cents += cost_cents - int(billing["reserved_cents"])
                        session.spent_cents = max(0, session.spent_cents)
                self.db.commit()
            return
        organization_id = "default"
        if payload.get("session_id"):
            from app.models.entities import ParliamentSession

            session = self.db.get(ParliamentSession, payload["session_id"])
            if session is not None:
                organization_id = session.organization_id
        self.db.add(
            ModelCall(
                session_id=payload.get("session_id"),
                organization_id=organization_id,
                purpose=purpose,
                model="mock" if self.settings.use_mock_model else self.settings.openai_model,
                prompt_version=prompt_version_for(purpose),
                prompt_tokens=approx_prompt,
                completion_tokens=approx_completion,
                latency_ms=latency_ms,
                cost_cents=cost_cents,
                reserved_cents=billing["reserved_cents"],
                success=success,
                idempotency_key=billing["idempotency_key"],
                context_snapshot_id=payload.get("context_snapshot_id"),
                context_hash=payload.get("context_hash"),
                error=error,
            )
        )
        if billing.get("billable") and payload.get("session_id"):
            from app.models.entities import ParliamentSession

            session = self.db.get(ParliamentSession, payload["session_id"])
            if session is not None:
                session.spent_cents += cost_cents - int(billing["reserved_cents"])
                session.spent_cents = max(0, session.spent_cents)
        self.db.commit()

    def _mock_response(self, purpose: str, payload: dict[str, Any]) -> dict[str, Any]:
        text = str(payload)
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        score = int(digest[:2], 16)
        if purpose == "frame_motion":
            question = payload["question"].strip()
            motion = question if question.endswith("？") else f"是否应该执行以下决策：{question}？"
            return {
                "motion": motion,
                "decision_goal": "形成可投票、可追溯的执行判断",
                "known_facts": ["用户已提出需要议会讨论的复杂问题"],
                "assumptions": ["当前信息不足时，代理必须显式标记不确定性"],
                "unknowns": ["预算、时间、组织约束和外部环境仍需核实"],
                "stakeholders": ["决策者", "执行团队", "受影响用户或客户"],
                "risks": ["信息不足", "机会成本", "执行偏差"],
                "success_criteria": ["结论可行动", "风险可追溯", "少数派意见被保留"],
                "failure_criteria": ["结论无法验证", "关键风险被忽略"],
                "complexity": "medium",
            }
        if purpose == "generate_roster":
            motion = str(payload.get("motion") or payload.get("original_question") or "")
            count = self._clamp_int(payload.get("agent_count"), 0, 50, 6)
            if any(word in motion for word in ["医疗", "健康", "患者", "医院", "药"]):
                templates = [
                    ("患安", "患者安全代表", "患者安全", "患者与照护者", "伤害预防和可解释告知"),
                    ("临证", "临床证据审查员", "临床医学", "临床团队", "指南、疗效和副作用证据"),
                    ("医合", "医疗合规观察员", "医疗合规", "监管和伦理委员会", "隐私、资质和伦理边界"),
                    ("院运", "医院运营负责人", "医疗运营", "一线医护和运营团队", "流程容量和人力负担"),
                    ("数安", "健康数据安全员", "数据安全", "数据主体和安全团队", "数据来源、授权和泄露影响"),
                    ("付费", "医保与支付审查员", "支付体系", "医保、商保和自费用户", "支付可及性和成本转移"),
                ]
            elif any(word in motion for word in ["市场", "东南亚", "出海", "渠道", "客户"]):
                templates = [
                    ("市需", "市场需求验证员", "市场需求", "目标客户和潜在买方", "需求强度和付费意愿"),
                    ("渠效", "渠道效率审查员", "渠道增长", "销售渠道和合作伙伴", "获客成本和渠道转化"),
                    ("地合", "区域合规观察员", "区域合规", "当地监管和合同相对方", "许可、隐私和本地规则"),
                    ("客迁", "客户迁移代表", "客户体验", "现有和新增客户", "迁移成本和信任损耗"),
                    ("竞应", "竞争反应模拟员", "竞争格局", "竞争对手和替代品", "竞品反制和价格压力"),
                    ("财压", "试点财务压测员", "财务回报", "预算所有者", "现金占用和回收周期"),
                ]
            else:
                templates = [
                    ("利害", "利益相关方代表", "利益影响", "直接受影响者", "收益和代价分配"),
                    ("执行", "执行负责人", "执行落地", "交付团队", "资源、依赖和里程碑"),
                    ("风险", "风险审查员", "风险管理", "风险承担者", "失败路径和止损信号"),
                    ("证据", "事实核验员", "证据质量", "事实和数据", "来源、样本和反例"),
                    ("合规", "合规观察员", "合规边界", "监管和合同方", "规则、许可和隐私"),
                    ("用户", "用户体验代表", "用户采用", "最终用户", "采用意愿和投诉风险"),
                ]
            personas = []
            focus_lanes = [
                "受益与受损分配",
                "落地依赖和资源瓶颈",
                "预算上限和现金压力",
                "失败路径和止损时点",
                "证据强度和反例质量",
                "监管合同和隐私边界",
                "采用意愿和信任成本",
                "竞争反应和替代路径",
                "长期机会成本",
                "少数派代价",
                "安全滥用和应急恢复",
                "规模化运营稳定性",
                "供应商和外部依赖",
                "组织协同和责任归属",
                "指标监测和复盘机制",
                "退出条件和迁移成本",
                "伦理影响和可解释性",
                "培训成本和执行误差",
                "服务连续性和兜底方案",
                "声誉风险和沟通策略",
            ]
            for index in range(count):
                name, title, domain, stakeholder, evidence_scope = templates[index % len(templates)]
                focus = focus_lanes[index % len(focus_lanes)]
                personas.append(
                    {
                        "name": f"{name}{index + 1}",
                        "title": title,
                        "domain": f"{domain}·{focus}",
                        "stakeholder": stakeholder,
                        "objective": f"从{stakeholder}的{focus}角度判断“{motion}”的推进条件、收益上限和不可接受代价。",
                        "risk_preference": "低风险，要求先证明关键风险可逆" if index % 2 else "中风险，允许小规模试点验证",
                        "evidence_standard": f"优先采信{evidence_scope}，并重点核验{focus}，结论必须标明证据编号和不确定性。",
                        "decision_metric": f"{domain}相关的{focus}、收益、风险、成本和可逆性",
                        "default_suspicion": f"怀疑议案低估了{stakeholder}在{focus}上的真实约束。",
                        "time_horizon": "先看三到六个月试点，再看一年以上外溢影响",
                        "reversal_condition": "出现高可信证据证明核心假设错误，或替代方案风险收益更优。",
                        "evidence_scope": f"{evidence_scope}；重点核验{focus}",
                        "debate_duty": f"围绕{focus}提出本领域最强判断，回应冲突观点，并说明接受或拒绝的理由。",
                        "distinct_reason": f"代表{stakeholder}，以{focus}区别于其他席位，证据范围聚焦{evidence_scope}。",
                        "skill": f"{title}方法：围绕{domain}和{focus}拆分事实、约束、指标和反转条件。",
                    }
                )
            return {"personas": personas, "diversity_review": "mock 按议案关键词生成差异化角色。"}
        if purpose == "regenerate_persona":
            motion = str(payload.get("motion") or "")
            index = self._clamp_int(payload.get("repair_index"), 0, 50, 0)
            domain = f"反事实验证{index + 1}"
            return {
                "persona": {
                    "name": f"反证{index + 1}",
                    "title": "反事实与少数派审查员",
                    "domain": domain,
                    "stakeholder": "可能被多数派忽略的少数利益方和反例场景",
                    "objective": f"专门寻找能够推翻“{motion}”主流判断的事实、边界和替代路径。",
                    "risk_preference": "高怀疑度，优先验证低概率高影响反例",
                    "evidence_standard": "只接受能直接改变关键假设的反例、失败案例或强约束证据。",
                    "decision_metric": "反例强度、失败代价、替代路径可行性和结论可逆性",
                    "default_suspicion": "怀疑已有角色忽略了少数派代价或把多数意见当成事实。",
                    "time_horizon": "同时审查短期异常信号和长期不可逆后果",
                    "reversal_condition": "如果反例被证据排除，且多数派方案具备清晰止损条件，则可以转向支持。",
                    "evidence_scope": "反例、失败先例、少数派意见和约束性事实",
                    "debate_duty": "挑战重复观点，提出一个此前无人覆盖的新反证角度。",
                    "distinct_reason": "该角色不是补充同类专业意见，而是专门承担反事实验证职责。",
                    "skill": "反事实审查：先假设主流判断错误，再寻找最小可证伪证据。",
                }
            }
        if purpose == "agent_statement":
            agent = payload["agent"]
            camp = agent["camp"]
            position = "support" if camp == "support" else "oppose"
            if camp == "chair":
                position = "support" if score % 2 else "oppose"
            changed = score % 5 == 0
            peer_points = self._default_peer_points(payload, "accepted")
            rejected_points = self._default_peer_points(payload, "rejected")
            evidence_codes = [
                str(item.get("evidence_code"))
                for item in payload.get("evidence", [])
                if isinstance(item, dict) and item.get("evidence_code")
            ][:2]
            return {
                "position": position,
                "main_claim": f"{agent['name']}认为议案需要从{agent['domain']}角度审慎推进。",
                "arguments": [
                    {
                        "claim": "当前结论必须绑定前置条件和止损条件",
                        "basis": "议案、轮次纪要和已隔离证据",
                        "certainty": 62 + score % 25,
                    },
                    {
                        "claim": "单一立场不足以覆盖执行风险",
                        "basis": "多代理辩论规则",
                        "certainty": 58 + score % 20,
                    },
                ],
                "rebuttal": "对方观点中关于机会或风险的提醒成立，但需要转化为可验证条件。",
                "discussion_response": self._default_discussion_response(payload),
                "accepted_opposing_points": peer_points,
                "rejected_opposing_points": rejected_points,
                "referenced_evidence_codes": evidence_codes,
                "assumptions": ["用户提供的信息基本准确", "执行团队可以复盘关键指标"],
                "questions_for_opponents": ["哪一项证据会让你改变最终投票？"],
                "stance_changed": changed,
                "confidence": 55 + score % 35,
            }
        if purpose == "vote":
            agent = payload["agent"]
            preferred = "support" if agent["current_stance"] in {"support", "neutral"} else "oppose"
            if agent["camp"] == "chair":
                preferred = "support" if score % 2 else "oppose"
            return {
                "vote": preferred,
                "confidence": 60 + score % 30,
                "top_reasons": [
                    "多数关键风险已被显式记录",
                    "结论包含前置条件和反转条件",
                    "行动建议可在后续复盘中验证",
                ],
                "largest_uncertainty": "外部环境和用户补充信息仍可能改变判断",
                "conditions_to_reverse_vote": ["新增高可信证据推翻核心假设"],
            }
        return {"ok": True}
