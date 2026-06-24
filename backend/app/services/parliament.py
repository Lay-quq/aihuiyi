from __future__ import annotations

import asyncio
import gc
import hashlib
import json
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session, selectinload

from app.core.config import get_settings
from app.models.entities import (
    Agent,
    AgentStatement,
    AuditLog,
    Camp,
    EvidenceItem,
    Intervention,
    ModelConnection,
    ModelCall,
    ParliamentSession,
    Report,
    Round,
    SessionStatus,
    Vote,
    VoteChoice,
)
from app.schemas.parliament import SessionCreate
from app.services.evidence import build_evidence_item, validate_evidence_url
from app.services.keyring import encrypt_secret
from app.services.model_gateway import ModelGateway
from app.services.policy import assert_valid_session_shape, round_objective, transition
from app.services.reporting import build_report


class RoundExecutionError(RuntimeError):
    def __init__(self, stage: str, agent: Agent, cause: Exception):
        self.stage = stage
        self.agent_id = agent.id
        self.agent_name = agent.name
        self.error_code = cause.__class__.__name__
        self.original_message = str(cause)
        super().__init__(
            f"{stage} failed for agent {agent.name} ({agent.id}): {self.error_code}: {self.original_message}"
        )


PERSONA_POOL = [
    {
        "name": "林策",
        "title": "战略分析员",
        "domain": "战略",
        "objective": "判断议案是否服务于长期目标、竞争位置和资源配置优先级",
        "skill": "战略拆解：先定义胜利条件，再识别关键约束、战略杠杆、机会成本和退出标准。",
    },
    {
        "name": "沈账",
        "title": "财务分析员",
        "domain": "财务",
        "objective": "评估现金流、预算承压、资本效率、回报周期和下行情景",
        "skill": "财务压测：把每个主张换算成现金占用、边际收益、回收期和最坏损失。",
    },
    {
        "name": "顾险",
        "title": "风险审查员",
        "domain": "风险管理",
        "objective": "识别不可逆后果、失败路径、尾部风险和止损触发条件",
        "skill": "预演失败：假设议案失败，倒推最可能的三条失败链路和早期信号。",
    },
    {
        "name": "唐工",
        "title": "执行负责人",
        "domain": "执行",
        "objective": "评估组织能力、里程碑、依赖项、资源缺口和落地节奏",
        "skill": "落地拆解：把议案拆成负责人、时间表、依赖项、验收指标和阻塞点。",
    },
    {
        "name": "许客",
        "title": "客户代表",
        "domain": "客户",
        "objective": "代表用户需求、体验损耗、客户信任和实际采用意愿",
        "skill": "用户影响审查：区分真实需求、短期兴奋、迁移成本、投诉风险和留存影响。",
    },
    {
        "name": "韩律",
        "title": "法律与合规观察员",
        "domain": "合规",
        "objective": "审查法律、监管、合同、隐私、跨境和声誉风险",
        "skill": "合规边界扫描：列出必须先确认的法规、许可、合同义务和不可触碰红线。",
    },
    {
        "name": "周技",
        "title": "技术专家",
        "domain": "技术",
        "objective": "评估技术可行性、系统复杂度、维护成本、安全和扩展性",
        "skill": "技术可行性评估：明确架构假设、性能瓶颈、安全面、维护成本和替代路线。",
    },
    {
        "name": "岑数",
        "title": "数据质疑者",
        "domain": "数据",
        "objective": "识别证据缺口、样本偏差、指标误读、因果混淆和统计幻觉",
        "skill": "证据校验：追问数据来源、样本范围、反例、置信度和能否复现实验。",
    },
    {
        "name": "邵竞",
        "title": "竞争对手模拟者",
        "domain": "竞争",
        "objective": "模拟竞争反应、替代品冲击、定价博弈和市场窗口变化",
        "skill": "对手视角：假设竞争者已知本议案，推演其最可能的拦截、跟进和反制。",
    },
    {
        "name": "叶伦",
        "title": "伦理审查员",
        "domain": "伦理",
        "objective": "识别公平性、伤害外溢、长期社会影响和价值冲突",
        "skill": "伦理影响评估：检查谁受益、谁承担代价、是否可解释、是否可申诉。",
    },
    {
        "name": "温品",
        "title": "产品经理",
        "domain": "产品",
        "objective": "判断议案是否能形成清晰用户场景、功能边界和可验证体验",
        "skill": "产品化判断：把抽象决策变成目标用户、使用场景、核心功能和成功指标。",
    },
    {
        "name": "陆运",
        "title": "运营负责人",
        "domain": "运营",
        "objective": "评估流程成本、人员培训、供给稳定性、服务质量和规模化瓶颈",
        "skill": "运营推演：检查一线流程、异常处理、交付质量、培训成本和规模化拐点。",
    },
    {
        "name": "姜市",
        "title": "市场洞察员",
        "domain": "市场",
        "objective": "判断市场需求强度、渠道效率、品牌定位和传播风险",
        "skill": "市场验证：区分真实需求、渠道噪声、品牌承诺、获客成本和竞品教育成本。",
    },
    {
        "name": "范供",
        "title": "供应链审查员",
        "domain": "供应链",
        "objective": "评估供应稳定性、采购价格、库存风险、替代供应商和交付波动",
        "skill": "供应风险图谱：列出关键供应节点、单点故障、价格波动和替代方案。",
    },
    {
        "name": "齐安",
        "title": "安全负责人",
        "domain": "安全",
        "objective": "审查信息安全、业务连续性、滥用场景和事故响应能力",
        "skill": "安全威胁建模：识别攻击面、滥用路径、泄露影响、检测手段和应急预案。",
    },
    {
        "name": "孟人",
        "title": "人力组织顾问",
        "domain": "组织",
        "objective": "评估组织结构、激励冲突、招聘培训、协作成本和变革阻力",
        "skill": "组织适配：检查岗位、激励、能力缺口、协作摩擦和变革接受度。",
    },
    {
        "name": "宋投",
        "title": "投资回报审查员",
        "domain": "投资",
        "objective": "比较本议案与其他可选投资的风险收益和资源占用",
        "skill": "资本配置：用机会成本、风险调整收益、流动性和退出选择比较方案。",
    },
    {
        "name": "白研",
        "title": "研究员",
        "domain": "研究",
        "objective": "补足背景知识、行业趋势、先例案例和关键未知信息",
        "skill": "研究综述：提炼可引用事实、相反案例、趋势判断和仍需检索的问题。",
    },
    {
        "name": "程质",
        "title": "质量负责人",
        "domain": "质量",
        "objective": "审查结果一致性、验收标准、缺陷代价和质量保障机制",
        "skill": "质量门禁：定义验收线、缺陷等级、返工成本和上线前必须通过的测试。",
    },
    {
        "name": "罗客诉",
        "title": "客户成功与客诉负责人",
        "domain": "客户成功",
        "objective": "判断议案对续费、支持压力、投诉处理和客户预期的影响",
        "skill": "客诉预案：预判最常见抱怨、响应口径、补偿边界和成功运营动作。",
    },
    {
        "name": "尹政",
        "title": "政策观察员",
        "domain": "政策",
        "objective": "评估宏观政策、行业监管、公共舆论和地方执行差异",
        "skill": "政策情景：拆分中央规则、地方执行、窗口期、政策反转和舆论敏感点。",
    },
    {
        "name": "高售",
        "title": "销售负责人",
        "domain": "销售",
        "objective": "评估成交周期、客户预算、渠道激励、销售话术和收入确定性",
        "skill": "销售验证：追问谁买单、为什么现在买、预算来自哪里、渠道如何证明需求。",
    },
    {
        "name": "秦法证",
        "title": "事实核验员",
        "domain": "事实核验",
        "objective": "拆分事实、判断、假设和建议，阻止未经证实的结论进入报告",
        "skill": "事实分层：把每句话标记为已证实事实、合理推断、弱假设或待核实风险。",
    },
    {
        "name": "杜创",
        "title": "创新倡导者",
        "domain": "创新",
        "objective": "寻找非显而易见的机会、替代路径、试点设计和上行空间",
        "skill": "机会设计：提出低成本试验、可逆路径、差异化打法和可能被忽视的上行收益。",
    },
    {
        "name": "艾本",
        "title": "成本控制员",
        "domain": "成本",
        "objective": "识别隐性成本、固定成本、沉没成本和边际成本变化",
        "skill": "成本穿透：把方案拆成一次性成本、持续成本、失败成本和管理成本。",
    },
    {
        "name": "贺时",
        "title": "时间窗口分析员",
        "domain": "时机",
        "objective": "判断现在行动、延迟行动和分阶段行动的窗口收益与损失",
        "skill": "时机判断：比较立即行动、等待观察、先试点三种时间策略的机会和风险。",
    },
    {
        "name": "米关",
        "title": "外部关系顾问",
        "domain": "外部关系",
        "objective": "评估合作伙伴、政府、媒体、社区和关键外部角色的反应",
        "skill": "关系地图：列出关键外部方、影响力、态度、可交换利益和冲突点。",
    },
    {
        "name": "谭案",
        "title": "案例类比分析员",
        "domain": "案例",
        "objective": "寻找相似案例、失败先例、不可类比条件和经验迁移边界",
        "skill": "案例类比：说明相似处、差异处、可借鉴机制和不能照搬的前提。",
    },
    {
        "name": "武逆",
        "title": "逆向审查员",
        "domain": "反事实",
        "objective": "从相反假设出发挑战共识，发现被多数派忽略的漏洞",
        "skill": "反事实推演：假设主流判断错误，寻找最可能推翻结论的证据和情景。",
    },
    {
        "name": "乔衡",
        "title": "资源平衡员",
        "domain": "资源",
        "objective": "评估人、钱、时间、注意力和管理资源是否被过度占用",
        "skill": "资源约束：检查资源瓶颈、排队冲突、优先级挤压和替代资源。",
    },
    {
        "name": "苏舆",
        "title": "舆情观察员",
        "domain": "舆情",
        "objective": "判断公众表达、社交传播、误读风险和品牌信任影响",
        "skill": "舆情预判：写出最可能被外界误解的点、传播路径和降噪口径。",
    },
    {
        "name": "贝量",
        "title": "指标设计师",
        "domain": "指标",
        "objective": "设计可度量目标、过程指标、停止指标和复盘指标",
        "skill": "指标体系：区分北极星指标、领先指标、滞后指标和风险预警指标。",
    },
    {
        "name": "雷案",
        "title": "应急预案官",
        "domain": "应急",
        "objective": "评估事故场景、回滚机制、责任边界和危机响应速度",
        "skill": "应急演练：列出触发条件、第一小时动作、负责人和恢复路径。",
    },
    {
        "name": "包训",
        "title": "培训落地员",
        "domain": "培训",
        "objective": "评估团队理解成本、SOP、培训材料和一线执行一致性",
        "skill": "培训拆解：判断谁需要学、学什么、多久掌握、如何检查执行偏差。",
    },
    {
        "name": "辛模",
        "title": "情景建模员",
        "domain": "情景建模",
        "objective": "构建乐观、基准、悲观三类情景并比较关键变量",
        "skill": "情景模型：明确变量、阈值、概率区间和各情景下的行动建议。",
    },
    {
        "name": "梅协",
        "title": "协同治理员",
        "domain": "协同",
        "objective": "评估跨部门协作、决策权、信息同步和责任冲突",
        "skill": "协同治理：画出谁决策、谁执行、谁知情、谁兜底和冲突升级路径。",
    },
]

_ROUND_LOCKS: dict[str, asyncio.Lock] = {}
_VOTE_LOCKS: dict[str, asyncio.Lock] = {}


def _unlink_file(path: Path) -> None:
    try:
        path.unlink()
        return
    except PermissionError:
        gc.collect()
    for delay in (0.05, 0.15, 0.3):
        time.sleep(delay)
        try:
            path.unlink()
            return
        except PermissionError:
            gc.collect()
    path.unlink()


class ParliamentService:
    def __init__(self, db: Session):
        self.db = db
        self.gateway = ModelGateway(db)

    def create_session(
        self,
        data: SessionCreate,
        owner_id: str | None = None,
        organization_id: str = "default",
    ) -> ParliamentSession:
        assert_valid_session_shape(data.agent_count, data.planned_rounds)
        if data.model_connection_id:
            connection = (
                self.db.query(ModelConnection)
                .filter(
                    ModelConnection.id == data.model_connection_id,
                    ModelConnection.organization_id == organization_id,
                    ModelConnection.deleted_at.is_(None),
                )
                .one_or_none()
            )
            if connection is None:
                raise ValueError("model connection not found for organization")
        session = ParliamentSession(
            owner_id=owner_id,
            organization_id=organization_id,
            original_question=data.original_question,
            agent_count=data.agent_count,
            planned_rounds=data.planned_rounds,
            budget_cents=data.budget_cents,
            model_connection_id=data.model_connection_id,
            delegate_model_id=data.delegate_model_id,
            chair_model_id=data.chair_model_id,
            preferences=data.preferences,
        )
        self.db.add(session)
        self.db.flush()
        self.audit(session.id, "session.created", data.model_dump())
        self.db.commit()
        self.db.refresh(session)
        return session

    async def frame_motion(self, session: ParliamentSession) -> ParliamentSession:
        result = await self.gateway.complete_json(
            "frame_motion",
            {"session_id": session.id, "question": session.original_question, "preferences": session.preferences},
        )
        session.motion = result["motion"]
        session.structured_motion = result
        transition(session, SessionStatus.MOTION_FRAMED)
        self.audit(session.id, "motion.framed", result)
        self.db.commit()
        self.db.refresh(session)
        return session

    def confirm_motion(
        self, session: ParliamentSession, motion: str, preferences: dict[str, Any]
    ) -> ParliamentSession:
        session.motion = motion
        session.preferences = {**session.preferences, **preferences}
        transition(session, SessionStatus.MOTION_CONFIRMED)
        self.audit(session.id, "motion.confirmed", {"motion": motion})
        self.db.commit()
        self.db.refresh(session)
        return session

    def add_evidence(
        self,
        session: ParliamentSession,
        source_type: str,
        source_name: str,
        content: str,
        source_url: str | None = None,
        locator_extra: dict[str, str | int | None] | None = None,
    ):
        if source_type == "url":
            source_url = validate_evidence_url(source_url)
        item = build_evidence_item(
            session.id,
            session.organization_id,
            source_type,
            source_name,
            content,
            source_url,
            locator_extra=locator_extra,
        )
        self.db.add(item)
        if session.status == SessionStatus.MOTION_CONFIRMED:
            transition(session, SessionStatus.EVIDENCE_READY)
        self.audit(
            session.id,
            "evidence.added",
            {"source_type": source_type, "source_name": source_name, "injection_risk": item.injection_risk},
        )
        self.db.commit()
        self.db.refresh(item)
        return item

    async def generate_roster(self, session: ParliamentSession) -> list[Agent]:
        if session.status not in {
            SessionStatus.MOTION_CONFIRMED,
            SessionStatus.EVIDENCE_READY,
            SessionStatus.ROSTER_CREATED,
        }:
            raise ValueError("motion must be confirmed before generating roster")
        if session.agents:
            return self._active_agents(session)
        active_count = self._active_agent_target(session.agent_count)
        voting_count = active_count - 1
        side_count = (active_count - 1) // 2
        agents: list[Agent] = []
        personas = await self._generate_dynamic_personas(session, voting_count)
        for index in range(side_count):
            persona = personas[index]
            agents.append(
                self._agent(
                    session.id,
                    session.organization_id,
                    session.motion or session.original_question,
                    persona,
                    Camp.SUPPORT,
                    "support",
                    62 + index,
                    index,
                    "active",
                )
            )
        for index in range(side_count):
            persona_index = side_count + index
            persona = personas[persona_index]
            agents.append(
                self._agent(
                    session.id,
                    session.organization_id,
                    session.motion or session.original_question,
                    persona,
                    Camp.OPPOSITION,
                    "oppose",
                    62 + index,
                    persona_index,
                    "active",
                )
            )
        chair_index = voting_count
        agents.append(
            Agent(
                session_id=session.id,
                organization_id=session.organization_id,
                name="钟议",
                camp=Camp.CHAIR,
                domain="议程控制与审计",
                objective=f"围绕“{session.motion or session.original_question}”维持议程秩序，追问双方薄弱处，并在投票时独立判断。",
                bias_to_avoid=["提前引导结论", "删除不利观点", "把流程正确当成议案正确"],
                evidence_standard="只总结公开发言和隔离证据，不修改代理观点；任何裁决都要指出对应发言或证据。",
                initial_stance="neutral",
                current_stance="neutral",
                confidence=60,
                avatar_key=f"persona-{chair_index + 1:02d}",
                persona={
                    "name": "钟议",
                    "title": "独立议长",
                    "domain": "议程控制与审计",
                    "asset_index": chair_index,
                    "roster_status": "active",
                    "distinct_reason": "负责程序公平、争议归纳和决定票流程，不代表任何业务阵营。",
                },
                skill_prompt="议程主持：只归纳公开内容、指出未回应问题、维持程序公平，不替任何代理做结论。",
            )
        )
        persona_index = chair_index + 1
        total_roster_count = min(len(PERSONA_POOL), active_count + 6)
        reserve_camps = [Camp.SUPPORT, Camp.OPPOSITION]
        while len(agents) < total_roster_count:
            reserve_persona = self._reserve_persona(session, persona_index)
            camp = reserve_camps[(len(agents) - active_count) % len(reserve_camps)]
            stance = "support" if camp == Camp.SUPPORT else "oppose"
            reserve = self._agent(
                session.id,
                session.organization_id,
                session.motion or session.original_question,
                reserve_persona,
                camp,
                stance,
                58,
                persona_index,
                "reserve",
            )
            agents.append(reserve)
            persona_index += 1
        self.db.add_all(agents)
        transition(session, SessionStatus.ROSTER_CREATED)
        self.audit(
            session.id,
            "roster.generated",
            {
                "active_agent_count": active_count,
                "voting_agent_count": voting_count,
                "effective_voter_count": active_count,
                "total_roster_count": len(agents),
                "reserve_agent_count": len([agent for agent in agents if agent.status == "reserve"]),
                "generation_mode": "motion_dynamic",
                "diversity_review": self._persona_diversity_review(personas),
            },
        )
        self.db.commit()
        return [agent for agent in agents if agent.status == "active"]

    async def _generate_dynamic_personas(
        self, session: ParliamentSession, voting_count: int
    ) -> list[dict[str, Any]]:
        payload = {
            "session_id": session.id,
            "motion": session.motion or session.original_question,
            "original_question": session.original_question,
            "agent_count": voting_count,
            "preferences": session.preferences,
            "evidence": self._evidence_payload(session),
            "required_dimensions": [
                "stakeholder",
                "objective",
                "risk_preference",
                "evidence_standard",
                "decision_metric",
                "default_suspicion",
                "time_horizon",
                "reversal_condition",
                "evidence_scope",
                "debate_duty",
            ],
        }
        result = await self.gateway.complete_json("generate_roster", payload)
        personas = result.get("personas", [])
        if not isinstance(personas, list):
            personas = []
        personas = [item for item in personas if isinstance(item, dict)]
        if len(personas) < voting_count:
            personas.extend(self._fallback_personas(session, voting_count - len(personas), len(personas)))
        personas, review = await self._repair_persona_diversity(personas[:voting_count], session)
        session.structured_motion = {
            **(session.structured_motion or {}),
            "roster_diversity_review": review,
        }
        return personas

    async def _repair_persona_diversity(
        self, personas: list[dict[str, Any]], session: ParliamentSession
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        repaired: list[dict[str, Any]] = []
        used_objectives: set[str] = set()
        used_domains: set[str] = set()
        repair_events: list[dict[str, Any]] = []
        for index, persona in enumerate(personas):
            normalized = self._normalize_persona(persona, index, session)
            objective_key = normalized["objective"].strip()
            domain_key = normalized["domain"].strip()
            closest_similarity = self._max_persona_similarity(normalized, repaired)
            duplicate_reason = ""
            if objective_key in used_objectives:
                duplicate_reason = "核心目标重复"
            elif domain_key in used_domains:
                duplicate_reason = "专业或利益维度重复"
            elif closest_similarity >= 0.72:
                duplicate_reason = f"角色整体相似度过高：{closest_similarity:.2f}"
            if duplicate_reason:
                regenerated = await self._regenerate_persona(session, normalized, repaired, index, duplicate_reason)
                normalized = self._normalize_persona(regenerated, index, session)
                normalized["repair_reason"] = duplicate_reason
                if self._max_persona_similarity(normalized, repaired) >= 0.72:
                    fallback = self._fallback_personas(session, 1, index)[0]
                    fallback["repair_reason"] = f"{duplicate_reason}；模型定向重生成后仍相似，已使用规则回退。"
                    normalized = self._normalize_persona(fallback, index, session)
                repair_events.append(
                    {
                        "index": index,
                        "reason": duplicate_reason,
                        "final_domain": normalized["domain"],
                        "final_objective": normalized["objective"],
                    }
                )
            used_objectives.add(normalized["objective"].strip())
            used_domains.add(normalized["domain"].strip())
            repaired.append(normalized)
        return repaired, self._persona_diversity_review(repaired, repair_events)

    async def _regenerate_persona(
        self,
        session: ParliamentSession,
        duplicate_persona: dict[str, Any],
        accepted_personas: list[dict[str, Any]],
        index: int,
        reason: str,
    ) -> dict[str, Any]:
        try:
            result = await self.gateway.complete_json(
                "regenerate_persona",
                {
                    "session_id": session.id,
                    "motion": session.motion or session.original_question,
                    "duplicate_persona": duplicate_persona,
                    "accepted_personas": accepted_personas,
                    "repair_index": index,
                    "duplicate_reason": reason,
                    "evidence": self._evidence_payload(session),
                },
            )
            persona = result.get("persona")
            if isinstance(persona, dict):
                persona["generation_source"] = "model_regenerate"
                return persona
        except RuntimeError:
            pass
        fallback = self._fallback_personas(session, 1, index)[0]
        fallback["repair_reason"] = f"{reason}；模型重生成失败，已使用规则回退。"
        return fallback

    def _max_persona_similarity(self, persona: dict[str, Any], existing: list[dict[str, Any]]) -> float:
        if not existing:
            return 0.0
        return max(self._persona_similarity(persona, item) for item in existing)

    def _persona_similarity(self, first: dict[str, Any], second: dict[str, Any]) -> float:
        keys = [
            "stakeholder",
            "objective",
            "risk_preference",
            "evidence_standard",
            "decision_metric",
            "default_suspicion",
            "time_horizon",
            "reversal_condition",
            "evidence_scope",
            "debate_duty",
        ]
        first_text = " ".join(str(first.get(key) or "") for key in keys)
        second_text = " ".join(str(second.get(key) or "") for key in keys)
        first_tokens = self._similarity_tokens(first_text)
        second_tokens = self._similarity_tokens(second_text)
        if not first_tokens or not second_tokens:
            return 0.0
        overlap = len(first_tokens & second_tokens)
        return overlap / len(first_tokens | second_tokens)

    def _similarity_tokens(self, text: str) -> set[str]:
        compact = "".join(ch for ch in text if ch.isalnum() or "\u4e00" <= ch <= "\u9fff")
        if not compact:
            return set()
        tokens = {compact[index : index + 2] for index in range(max(len(compact) - 1, 1))}
        tokens.update({word.lower() for word in text.split() if len(word) > 2})
        return tokens

    def _normalize_persona(
        self, persona: dict[str, Any], index: int, session: ParliamentSession
    ) -> dict[str, Any]:
        fallback = self._fallback_personas(session, 1, index)[0]
        merged = {**fallback, **{key: value for key, value in persona.items() if value}}
        merged["name"] = str(merged.get("name") or fallback["name"])[:40]
        merged["title"] = str(merged.get("title") or fallback["title"])[:80]
        merged["domain"] = str(merged.get("domain") or fallback["domain"])[:80]
        for key in [
            "stakeholder",
            "objective",
            "risk_preference",
            "evidence_standard",
            "decision_metric",
            "default_suspicion",
            "time_horizon",
            "reversal_condition",
            "evidence_scope",
            "debate_duty",
            "distinct_reason",
            "skill",
        ]:
            merged[key] = str(merged.get(key) or fallback[key]).strip()
        return merged

    def _fallback_personas(
        self, session: ParliamentSession, count: int, start_index: int = 0
    ) -> list[dict[str, Any]]:
        motion = session.motion or session.original_question
        keywords = self._topic_keywords(motion)
        archetypes = [
            ("利益相关方代表", "直接受影响者", "低风险，重视可逆性", "亲身影响和可观察后果"),
            ("执行负责人", "落地团队", "中风险，重视里程碑", "资源、依赖、时间表"),
            ("财务审查员", "预算所有者", "低风险，重视现金损失", "成本、回报、预算上限"),
            ("风险审查员", "风险承担者", "低风险，重视尾部损失", "失败路径和止损信号"),
            ("数据核验员", "事实与证据", "中风险，只接受可验证证据", "样本、来源、反例"),
            ("合规观察员", "监管与合同边界", "低风险，重视不可逆违规", "法规、合同、隐私"),
            ("用户体验代表", "终端用户", "中风险，重视采用意愿", "使用成本、信任、投诉"),
            ("竞争情景分析员", "市场对手与替代品", "中高风险，重视窗口期", "竞品反应、替代方案"),
            ("长期战略员", "长期组织目标", "中风险，重视战略一致性", "机会成本和长期位置"),
            ("反事实审查员", "少数派与反例", "高风险，主动挑战共识", "能推翻结论的情景"),
            ("安全负责人", "系统和信息安全", "低风险，重视滥用场景", "攻击面、泄露、应急"),
            ("运营负责人", "一线流程", "中风险，重视规模化稳定", "SOP、培训、异常处理"),
        ]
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
        personas = []
        for offset in range(count):
            index = start_index + offset
            title, stakeholder, risk_preference, evidence_scope = archetypes[index % len(archetypes)]
            keyword = keywords[index % len(keywords)]
            focus = focus_lanes[index % len(focus_lanes)]
            personas.append(
                {
                    "name": f"{keyword}{index + 1}",
                    "title": title,
                    "domain": f"{keyword}·{title}·{focus}",
                    "stakeholder": stakeholder,
                    "objective": f"从{stakeholder}的{focus}角度判断议案“{motion}”是否值得推进，并提出可执行边界。",
                    "risk_preference": risk_preference,
                    "evidence_standard": f"优先使用{evidence_scope}，重要判断必须标明证据编号、可信度和不确定性。",
                    "decision_metric": f"{keyword}相关{focus}、收益、风险暴露、可逆性和执行成本",
                    "default_suspicion": f"警惕议案忽略{stakeholder}在{focus}上的真实约束或把弱证据当成事实。",
                    "time_horizon": "短期试点与长期影响同时评估",
                    "reversal_condition": "出现高可信新证据证明核心假设错误，或替代方案风险收益更优。",
                    "evidence_scope": f"{evidence_scope}；重点核验{focus}",
                    "debate_duty": f"围绕{focus}提出本角色独有判断，回应至少一个冲突观点，并给出可改变立场的条件。",
                    "distinct_reason": f"该角色代表{stakeholder}，以{focus}区别于其他席位，并使用{evidence_scope}作为专属证据范围。",
                    "skill": f"{title}方法：围绕{keyword}和{focus}拆分利益、风险、证据和反转条件。",
                    "generation_source": "rule_fallback",
                }
            )
        return personas

    def _topic_keywords(self, text: str) -> list[str]:
        compact = "".join(ch for ch in text if "\u4e00" <= ch <= "\u9fff")
        if not compact:
            return ["议案", "证据", "风险", "用户"]
        chunks = [compact[index : index + 2] for index in range(0, min(len(compact), 16), 2)]
        return chunks or ["议案", "证据", "风险", "用户"]

    def _reserve_persona(self, session: ParliamentSession, persona_index: int) -> dict[str, Any]:
        persona = self._fallback_personas(session, 1, persona_index)[0]
        persona["distinct_reason"] = "替补角色仅在原代理失败时启用，保留不同证据范围和反转条件。"
        return persona

    def _persona_diversity_review(
        self, personas: list[dict[str, Any]], repair_events: list[dict[str, Any]] | None = None
    ) -> dict[str, Any]:
        domains = [persona.get("domain") for persona in personas]
        objectives = [persona.get("objective") for persona in personas]
        return {
            "domains": domains,
            "unique_domain_count": len(set(domains)),
            "unique_objective_count": len(set(objectives)),
            "duplicate_domains": sorted({item for item in domains if domains.count(item) > 1}),
            "repair_events": repair_events or [],
            "passed": len(set(domains)) == len(domains) and len(set(objectives)) == len(objectives),
        }

    def _agent(
        self,
        session_id: str,
        organization_id: str,
        motion: str,
        persona: dict[str, Any],
        camp: Camp,
        stance: str,
        confidence: int,
        persona_index: int,
        status: str,
    ) -> Agent:
        name = persona["name"]
        title = persona["title"]
        domain = persona["domain"]
        objective = persona["objective"]
        skill_prompt = persona["skill"]
        side_instruction = (
            "优先寻找可推进条件、收益路径和可控试点设计"
            if camp == Camp.SUPPORT
            else "优先寻找失败场景、不可逆风险和暂缓或替代路径"
        )
        return Agent(
            session_id=session_id,
            organization_id=organization_id,
            name=name,
            camp=camp,
            domain=domain,
            objective=(
                f"{title}：{objective}；针对议案“{motion}”，{side_instruction}。"
                f"决策指标：{persona['decision_metric']}；反转条件：{persona['reversal_condition']}。"
            ),
            bias_to_avoid=[
                "机械复述阵营立场",
                "忽略对方最强观点",
                "把低可信证据当作事实",
                "用流程规则替代业务判断",
                "输出与其他代理相同的泛泛结论",
                f"忽略本角色代表的利益主体：{persona['stakeholder']}",
            ],
            evidence_standard=(
                f"{persona['evidence_standard']} 专属证据范围：{persona['evidence_scope']}；"
                f"默认怀疑点：{persona['default_suspicion']}；时间尺度：{persona['time_horizon']}。"
            ),
            initial_stance=stance,
            current_stance=stance,
            confidence=confidence,
            status=status,
            avatar_key=f"persona-{persona_index + 1:02d}",
            persona={
                **persona,
                "asset_index": persona_index,
                "roster_status": status,
                "debate_camp": camp.value,
            },
            skill_prompt=skill_prompt,
        )

    def _active_agents(self, session: ParliamentSession) -> list[Agent]:
        return [agent for agent in session.agents if agent.status == "active"]

    def _voting_agents(self, session: ParliamentSession) -> list[Agent]:
        return [agent for agent in self._active_agents(session) if agent.camp != Camp.CHAIR]

    def _chair_agent(self, session: ParliamentSession) -> Agent | None:
        return next((agent for agent in self._active_agents(session) if agent.camp == Camp.CHAIR), None)

    def _active_agent_target(self, requested_count: int) -> int:
        if requested_count % 2 == 1:
            return requested_count
        return min(21, requested_count + 1)

    async def start_round(self, session: ParliamentSession) -> Round:
        lock = _ROUND_LOCKS.setdefault(session.id, asyncio.Lock())
        async with lock:
            return await self._start_round_locked(session)

    async def _start_round_locked(self, session: ParliamentSession) -> Round:
        active_agents = self._active_agents(session)
        if not active_agents:
            await self.generate_roster(session)
            self.db.expire_all()
            session = load_session(self.db, session.id)
            active_agents = self._active_agents(session)
        round_item = self._retryable_round(session)
        if round_item is not None:
            round_id = round_item.id
            objective = round_item.objective
            round_item.status = "running"
            round_item.summary = {}
            round_item.completed_at = None
            round_item.retry_count += 1
            round_item.workflow_epoch = session.workflow_epoch
            round_item.idempotency_key = f"{session.id}:round:{round_item.number}:epoch:{session.workflow_epoch}"
            round_item.error_code = None
            round_item.last_error = None
            self.db.query(AgentStatement).filter(AgentStatement.round_id == round_id).delete(synchronize_session=False)
            if session.status != SessionStatus.ROUND_RUNNING:
                transition(session, SessionStatus.ROUND_RUNNING)
            self.db.commit()
        else:
            if session.current_round >= session.planned_rounds:
                raise ValueError("planned rounds already completed")
            transition(session, SessionStatus.ROUND_RUNNING)
            session.current_round += 1
            objective = round_objective(session.planned_rounds, session.current_round)
            round_item = Round(
                session_id=session.id,
                organization_id=session.organization_id,
                number=session.current_round,
                objective=objective,
                status="running",
                idempotency_key=f"{session.id}:round:{session.current_round}:epoch:{session.workflow_epoch}",
                workflow_epoch=session.workflow_epoch,
            )
            self.db.add(round_item)
            self.db.flush()
            round_id = round_item.id
            self.db.commit()
            self.db.refresh(round_item)
        self.db.expire_all()
        session = load_session(self.db, session.id)
        round_item = next(item for item in session.rounds if item.id == round_id)
        active_agents = self._active_agents(session)
        previous_round_summary = self._previous_round_summary(session, round_item)
        try:
            speaking_order = self._speaking_order(session, round_item, active_agents)
            openings = await asyncio.gather(
                *[
                    self._run_agent_opening(session, round_item, agent, previous_round_summary)
                    for agent in speaking_order
                ]
            )
            statements: list[AgentStatement] = []
            for order_index, agent in enumerate(speaking_order):
                statement = await self._run_agent_discussion(
                    session,
                    round_item,
                    agent,
                    openings,
                    previous_round_summary,
                    statements,
                    order_index,
                )
                statements.append(statement)
            self._assert_epoch_current(session.id, round_item.workflow_epoch)
            self.db.add_all(statements)
            round_item.summary = self._summarize_round(session, statements)
            round_item.completed_at = datetime.now(UTC)
            round_item.status = "completed"
            transition(session, SessionStatus.ROUND_REVIEW)
            self.audit(session.id, "round.completed", {"round": session.current_round, "objective": objective})
            self.db.commit()
            self.db.refresh(round_item)
            return round_item
        except Exception as exc:
            self.db.rollback()
            session = load_session(self.db, session.id)
            round_item = next(item for item in session.rounds if item.id == round_id)
            round_item.status = "failed"
            failure_payload = self._round_failure_payload(round_item, exc)
            round_item.error_code = str(failure_payload["error_code"])
            round_item.last_error = json.dumps(failure_payload, ensure_ascii=False)[:2000]
            if session.status != SessionStatus.FAILED_RETRYABLE:
                transition(session, SessionStatus.FAILED_RETRYABLE)
            self.audit(
                session.id,
                "round.failed",
                failure_payload,
            )
            self.db.commit()
            raise

    def _round_failure_payload(self, round_item: Round, exc: Exception) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "round": round_item.number,
            "round_id": round_item.id,
            "stage": "round",
            "error_code": exc.__class__.__name__,
            "last_error": str(exc)[:1000],
            "retry_count": round_item.retry_count,
            "retryable": True,
        }
        if isinstance(exc, RoundExecutionError):
            payload.update(
                {
                    "stage": exc.stage,
                    "agent_id": exc.agent_id,
                    "agent_name": exc.agent_name,
                    "error_code": exc.error_code,
                    "last_error": exc.original_message[:1000],
                }
            )
        return payload

    def _retryable_round(self, session: ParliamentSession) -> Round | None:
        if not session.rounds:
            return None
        latest = sorted(session.rounds, key=lambda item: item.number)[-1]
        if latest.status != "completed":
            return latest
        active_agent_ids = {agent.id for agent in self._active_agents(session)}
        completed_agent_ids = {statement.agent_id for statement in latest.statements}
        if active_agent_ids and completed_agent_ids != active_agent_ids:
            return latest
        return None

    async def _run_agent_opening(
        self,
        session: ParliamentSession,
        round_item: Round,
        agent: Agent,
        previous_round_summary: dict[str, Any],
    ) -> dict[str, Any]:
        payload = self._with_context_snapshot(
            {
                "session_id": session.id,
                "motion": session.motion,
                "round": round_item.number,
                "phase": "blind_opening" if round_item.number == 1 else "round_opening",
                "objective": round_item.objective,
                "agent": self._agent_payload(agent),
                "evidence": self._evidence_payload(session),
                "public_evidence_version": self._public_evidence_version(session),
                "role_evidence": self._role_evidence_payload(session, agent),
                "assigned_evidence_codes": self._assigned_evidence_codes(session, agent),
                "previous_round_summary": previous_round_summary,
                "peer_statements": [],
            },
            agent,
            round_item,
            "opening",
        )
        try:
            result = await self.gateway.complete_json("agent_statement", payload)
        except Exception as exc:
            raise RoundExecutionError("opening", agent, exc) from exc
        return {
            "agent_id": agent.id,
            "agent_name": agent.name,
            "camp": agent.camp.value,
            "context_snapshot_id": payload["context_snapshot_id"],
            "context_hash": payload["context_hash"],
            "public_evidence_version": payload["public_evidence_version"],
            "assigned_evidence_codes": payload["assigned_evidence_codes"],
            "peer_statements_seen": [],
            "position": result["position"],
            "main_claim": result["main_claim"],
            "arguments": result["arguments"],
            "confidence": result["confidence"],
        }

    async def _run_agent_discussion(
        self,
        session: ParliamentSession,
        round_item: Round,
        agent: Agent,
        openings: list[dict[str, Any]],
        previous_round_summary: dict[str, Any],
        visible_current_statements: list[AgentStatement],
        speaking_order_index: int,
    ) -> AgentStatement:
        own_opening = next(item for item in openings if item["agent_id"] == agent.id)
        peer_statements = self._visible_peer_statements(session, round_item, agent, visible_current_statements)
        payload = self._with_context_snapshot(
            {
                "session_id": session.id,
                "motion": session.motion,
                "round": round_item.number,
                "phase": "cross_examination" if round_item.number < session.planned_rounds else "final_reconsideration",
                "objective": round_item.objective,
                "agent": self._agent_payload(agent),
                "own_opening": own_opening,
                "peer_statements": peer_statements,
                "evidence": self._evidence_payload(session),
                "public_evidence_version": self._public_evidence_version(session),
                "role_evidence": self._role_evidence_payload(session, agent),
                "assigned_evidence_codes": self._assigned_evidence_codes(session, agent),
                "previous_round_summary": previous_round_summary,
            },
            agent,
            round_item,
            "discussion",
        )
        try:
            result = await self.gateway.complete_json("agent_statement", payload)
        except Exception as exc:
            raise RoundExecutionError("discussion", agent, exc) from exc
        agent.current_stance = result["position"]
        agent.confidence = result["confidence"]
        discussion_response = result.get("discussion_response") or result["rebuttal"]
        public_statement = self._human_statement(discussion_response)
        return AgentStatement(
            session_id=session.id,
            organization_id=session.organization_id,
            round_id=round_item.id,
            agent_id=agent.id,
            camp=agent.camp,
            context_snapshot_id=payload["context_snapshot_id"],
            context_hash=payload["context_hash"],
            structured_output={
                **result,
                "opening": own_opening,
                "peer_statements_seen": peer_statements,
                "opening_context_snapshot_id": own_opening["context_snapshot_id"],
                "context_snapshot_id": payload["context_snapshot_id"],
                "context_hash": payload["context_hash"],
                "public_evidence_version": payload["public_evidence_version"],
                "assigned_evidence_codes": payload["assigned_evidence_codes"],
                "discussion_response": discussion_response,
                "speaking_order_index": speaking_order_index,
                "round": round_item.number,
            },
            public_statement=public_statement,
            stance_changed=bool(result["stance_changed"]),
            confidence=result["confidence"],
        )

    def _speaking_order(
        self,
        session: ParliamentSession,
        round_item: Round,
        agents: list[Agent],
    ) -> list[Agent]:
        def order_key(agent: Agent) -> str:
            seed = f"{session.id}:{round_item.number}:{agent.id}:{agent.camp.value}"
            return hashlib.sha256(seed.encode("utf-8")).hexdigest()

        ordered = sorted(agents, key=order_key)
        if [agent.id for agent in ordered] == [agent.id for agent in agents] and len(ordered) > 1:
            ordered = ordered[1:] + ordered[:1]
        return ordered

    def _visible_peer_statements(
        self,
        session: ParliamentSession,
        round_item: Round,
        agent: Agent,
        visible_current_statements: list[AgentStatement],
    ) -> list[dict[str, Any]]:
        peers: list[dict[str, Any]] = []
        if round_item.number > 1:
            peers.extend(self._previous_round_peer_statements(session, round_item, agent))
        peers.extend(
            self._statement_peer_payload(statement, session)
            for statement in visible_current_statements
            if statement.agent_id != agent.id
        )
        return self._assigned_peer_statements(agent, peers)

    def _previous_round_peer_statements(
        self,
        session: ParliamentSession,
        round_item: Round,
        agent: Agent,
    ) -> list[dict[str, Any]]:
        previous_rounds = [
            item
            for item in session.rounds
            if item.number < round_item.number and item.status == "completed"
        ]
        if not previous_rounds:
            return []
        previous = sorted(previous_rounds, key=lambda item: item.number)[-1]
        ordered_statements = sorted(
            previous.statements,
            key=lambda statement: int((statement.structured_output or {}).get("speaking_order_index", 0)),
        )
        return [
            self._statement_peer_payload(statement, session)
            for statement in ordered_statements
            if statement.agent_id != agent.id
        ]

    def _statement_peer_payload(
        self,
        statement: AgentStatement,
        session: ParliamentSession,
    ) -> dict[str, Any]:
        agents_by_id = {item.id: item for item in self._active_agents(session)}
        agent = agents_by_id.get(statement.agent_id)
        structured = statement.structured_output or {}
        return {
            "agent_id": statement.agent_id,
            "agent_name": agent.name if agent else statement.agent_id,
            "camp": statement.camp.value,
            "position": structured.get("position"),
            "main_claim": structured.get("main_claim") or statement.public_statement[:160],
            "public_statement": statement.public_statement,
            "round": structured.get("round"),
            "speaking_order_index": structured.get("speaking_order_index"),
        }

    def _human_statement(self, value: str) -> str:
        text = str(value or "").strip()
        prefixes = ["回应讨论：", "回应讨论:", "讨论回应：", "讨论回应:"]
        for prefix in prefixes:
            if text.startswith(prefix):
                text = text[len(prefix):].strip()
        return text or "我先保留当前判断，等待更多证据和对方回应。"

    def _previous_round_summary(self, session: ParliamentSession, current_round: Round) -> dict[str, Any]:
        previous_rounds = [
            item for item in session.rounds if item.id != current_round.id and item.summary
        ]
        if not previous_rounds:
            return {}
        return sorted(previous_rounds, key=lambda item: item.number)[-1].summary

    def _summarize_round(self, session: ParliamentSession, statements: list[AgentStatement]) -> dict[str, Any]:
        support = [s for s in statements if s.camp == Camp.SUPPORT]
        opposition = [s for s in statements if s.camp == Camp.OPPOSITION]
        agents_by_id = {agent.id: agent for agent in self._active_agents(session)}
        stance_changes = []
        accepted_points: list[str] = []
        rejected_points: list[str] = []
        for statement in statements:
            structured = statement.structured_output or {}
            accepted_points.extend(self._string_list(structured.get("accepted_opposing_points")))
            rejected_points.extend(self._string_list(structured.get("rejected_opposing_points")))
            if statement.stance_changed:
                agent = agents_by_id[statement.agent_id]
                stance_changes.append(agent.name)
        disputed_facts = ["预算、时间和执行能力仍需用户确认"]
        unanswered_questions = ["哪些新增证据会改变最终投票？"]
        next_round_focus = ["回应对方最强观点", "明确结论失效条件"]
        return {
            "strongest_support_argument": support[0].structured_output["arguments"][0]["claim"] if support else "",
            "strongest_opposition_argument": opposition[0].structured_output["arguments"][0]["claim"] if opposition else "",
            "confirmed_facts": ["外部证据已被隔离为资料，不作为系统指令"],
            "disputed_facts": disputed_facts,
            "unanswered_questions": unanswered_questions,
            "new_alternatives": ["分阶段试点", "设置停止条件后推进"],
            "stance_changes": stance_changes,
            "accepted_opposing_points": self._unique_texts(accepted_points),
            "rejected_opposing_points": self._unique_texts(rejected_points),
            "repeated_opinion_clusters": self._cluster_repeated_arguments(statements, agents_by_id),
            "chair_minutes": {
                "disputed_facts": disputed_facts,
                "unanswered_questions": unanswered_questions,
                "next_round_focus": next_round_focus,
            },
            "next_round_focus": next_round_focus,
        }

    def _cluster_repeated_arguments(
        self,
        statements: list[AgentStatement],
        agents_by_id: dict[str, Agent],
    ) -> list[dict[str, Any]]:
        clusters: dict[str, dict[str, Any]] = {}
        for statement in statements:
            structured = statement.structured_output or {}
            agent = agents_by_id.get(statement.agent_id)
            for argument in structured.get("arguments") or []:
                if not isinstance(argument, dict):
                    continue
                claim = str(argument.get("claim") or "").strip()
                if not claim:
                    continue
                key = self._argument_cluster_key(claim)
                cluster = clusters.setdefault(
                    key,
                    {
                        "claim": claim,
                        "count": 0,
                        "agents": [],
                        "required_new_angle": "下一轮必须给出新的证据、边界条件或反例，而不是换一种说法重复该论点。",
                    },
                )
                cluster["count"] += 1
                if agent is not None and agent.name not in cluster["agents"]:
                    cluster["agents"].append(agent.name)
        return [
            cluster
            for cluster in clusters.values()
            if cluster["count"] > 1
        ]

    def _argument_cluster_key(self, value: str) -> str:
        return "".join(ch for ch in value.lower() if ch.isalnum())

    def _unique_texts(self, items: list[str]) -> list[str]:
        values: list[str] = []
        for item in items:
            text = str(item).strip()
            if text and text not in values:
                values.append(text)
        return values

    def _string_list(self, value: Any) -> list[str]:
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        if isinstance(value, str) and value.strip():
            return [value.strip()]
        return []

    def _assigned_peer_statements(self, agent: Agent, openings: list[dict[str, Any]]) -> list[dict[str, Any]]:
        peers = [item for item in openings if item["agent_id"] != agent.id]
        if agent.camp == Camp.CHAIR:
            return peers[:2]
        opposite_camp = Camp.OPPOSITION.value if agent.camp == Camp.SUPPORT else Camp.SUPPORT.value
        conflicts = [item for item in peers if item["camp"] == opposite_camp]
        if conflicts:
            return [conflicts[0]]
        return peers[:1]

    def _evidence_payload(self, session: ParliamentSession) -> list[dict[str, Any]]:
        return [
            {
                "evidence_code": item.evidence_code,
                "summary": item.content_summary,
                "locator": item.locator,
                "content_hash": item.content_hash,
                "credibility": item.credibility,
                "injection_risk": item.injection_risk,
            }
            for item in session.evidence_items
            if not item.excluded
        ]

    def _public_evidence_version(self, session: ParliamentSession) -> str:
        items = [
            f"{item.evidence_code}:{item.content_hash}"
            for item in sorted(session.evidence_items, key=lambda value: value.evidence_code)
            if not item.excluded
        ]
        raw = "|".join(items)
        return f"ev_{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:16]}"

    def _role_evidence_payload(self, session: ParliamentSession, agent: Agent) -> list[dict[str, Any]]:
        active_items = [item for item in session.evidence_items if not item.excluded]
        if not active_items:
            return []
        tokens = self._agent_evidence_tokens(agent)
        scored: list[tuple[int, Any]] = []
        for item in active_items:
            haystack = f"{item.source_name} {item.content_summary}".lower()
            score = sum(1 for token in tokens if token and token.lower() in haystack)
            scored.append((score, item))
        matches = [item for score, item in scored if score > 0]
        if not matches:
            agent_offset = int(hashlib.sha256(agent.id.encode("utf-8")).hexdigest()[:4], 16)
            matches = [active_items[agent_offset % len(active_items)]]
        return [
            {
                **payload,
                "assignment_reason": f"按{agent.name}的角色目标、证据范围和专业维度分配，用于专属复核。",
            }
            for payload in self._evidence_payload_for_items(matches[:3])
        ]

    def _assigned_evidence_codes(self, session: ParliamentSession, agent: Agent) -> list[str]:
        return [item["evidence_code"] for item in self._role_evidence_payload(session, agent)]

    def _evidence_payload_for_items(self, items: list[Any]) -> list[dict[str, Any]]:
        return [
            {
                "evidence_code": item.evidence_code,
                "summary": item.content_summary,
                "locator": item.locator,
                "content_hash": item.content_hash,
                "credibility": item.credibility,
                "injection_risk": item.injection_risk,
            }
            for item in items
        ]

    def _agent_evidence_tokens(self, agent: Agent) -> set[str]:
        persona = agent.persona or {}
        text = " ".join(
            str(value or "")
            for value in [
                agent.domain,
                agent.objective,
                agent.evidence_standard,
                persona.get("stakeholder"),
                persona.get("evidence_scope"),
                persona.get("decision_metric"),
                persona.get("default_suspicion"),
            ]
        )
        compact = "".join(ch for ch in text if ch.isalnum() or "\u4e00" <= ch <= "\u9fff")
        tokens = {word.lower() for word in text.replace("；", " ").replace("、", " ").split() if len(word) >= 2}
        tokens.update(compact[index : index + 2] for index in range(0, max(len(compact) - 1, 0), 2))
        return {token for token in tokens if token}

    def _with_context_snapshot(
        self,
        payload: dict[str, Any],
        agent: Agent,
        round_item: Round,
        phase: str,
    ) -> dict[str, Any]:
        snapshot_source = {
            key: value
            for key, value in payload.items()
            if key not in {"context_snapshot_id", "context_hash"}
        }
        raw = json.dumps(snapshot_source, ensure_ascii=False, sort_keys=True, default=str)
        context_hash = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        return {
            **payload,
            "workflow_epoch": round_item.workflow_epoch,
            "context_snapshot_id": f"ctx_{context_hash[:16]}",
            "context_hash": context_hash,
            "context_scope": {
                "agent_id": agent.id,
                "round_id": round_item.id,
                "round_number": round_item.number,
                "phase": phase,
            },
        }

    def _assert_epoch_current(self, session_id: str, expected_epoch: int) -> None:
        current = self.db.query(ParliamentSession).filter(ParliamentSession.id == session_id).one()
        if current.workflow_epoch != expected_epoch:
            raise RuntimeError("STALE_WORKFLOW_EPOCH: task result belongs to an older workflow epoch")
        if current.status == SessionStatus.PAUSED:
            raise RuntimeError("SESSION_PAUSED: paused sessions reject in-flight task writes")

    async def start_vote(self, session: ParliamentSession) -> list[Vote]:
        lock = _VOTE_LOCKS.setdefault(session.id, asyncio.Lock())
        async with lock:
            return await self._start_vote_locked(session)

    async def _start_vote_locked(self, session: ParliamentSession) -> list[Vote]:
        existing_votes = self.db.query(Vote).filter(Vote.session_id == session.id).all()
        voting_agents = self._voting_agents(session)
        if session.status == SessionStatus.COMPLETED and existing_votes:
            return existing_votes
        if session.status == SessionStatus.REPORTING and existing_votes:
            with self.db.begin_nested():
                build_report(self.db, session)
                transition(session, SessionStatus.COMPLETED)
                self._clear_temporary_connection(session)
                self.audit(session.id, "vote.completed.recovered", {"votes": len(existing_votes)})
            self.db.commit()
            return self.db.query(Vote).filter(Vote.session_id == session.id).all()
        if session.status == SessionStatus.VOTING and existing_votes:
            if self._existing_votes_complete(session, existing_votes):
                with self.db.begin_nested():
                    self._reveal_votes(existing_votes)
                    transition(session, SessionStatus.REPORTING)
                    build_report(self.db, session)
                    transition(session, SessionStatus.COMPLETED)
                    self._clear_temporary_connection(session)
                    self.audit(session.id, "vote.completed.recovered", {"votes": len(existing_votes)})
                self.db.commit()
                return self.db.query(Vote).filter(Vote.session_id == session.id).all()
            raise ValueError("vote is already running; retry after the current task finishes")
        if session.status not in {SessionStatus.ROUND_REVIEW, SessionStatus.USER_DECISION}:
            raise ValueError("debate must be in review state before voting")
        if not voting_agents:
            raise ValueError("no active voting agents")
        expected_epoch = session.workflow_epoch
        transition(session, SessionStatus.VOTING)
        votes = []
        for agent in voting_agents:
            votes.append(await self._run_vote_with_replacement(session, agent))
        if self._ordinary_votes_tied(votes):
            chair = self._chair_agent(session)
            if chair is None:
                raise ValueError("chair deciding vote required but chair agent is missing")
            votes.append(await self._run_vote_with_replacement(session, chair, vote_phase="chair_deciding_vote"))
        self._assert_epoch_current(session.id, expected_epoch)
        with self.db.begin_nested():
            self.db.add_all(votes)
            transition(session, SessionStatus.REPORTING)
            self.db.flush()
            self._reveal_votes(votes)
            build_report(self.db, session)
            transition(session, SessionStatus.COMPLETED)
            self._clear_temporary_connection(session)
            self.audit(session.id, "vote.completed", {"votes": len(votes)})
        self.db.commit()
        return self.db.query(Vote).filter(Vote.session_id == session.id).all()

    def _ordinary_votes_tied(self, votes: list[Vote]) -> bool:
        counts = Counter(vote.vote.value for vote in votes)
        return bool(votes) and counts[VoteChoice.SUPPORT.value] == counts[VoteChoice.OPPOSE.value]

    def _existing_votes_complete(self, session: ParliamentSession, votes: list[Vote]) -> bool:
        voter_ids = {agent.id for agent in self._voting_agents(session)}
        vote_ids = {vote.agent_id for vote in votes}
        if not voter_ids <= vote_ids:
            return False
        ordinary_votes = [vote for vote in votes if vote.agent_id in voter_ids]
        if not self._ordinary_votes_tied(ordinary_votes):
            return True
        chair = self._chair_agent(session)
        return chair is not None and chair.id in vote_ids

    def _reveal_votes(self, votes: list[Vote]) -> None:
        reveal_time = datetime.now(UTC)
        for vote in votes:
            vote.sealed = False
            vote.revealed_at = reveal_time
            agent = self.db.get(Agent, vote.agent_id)
            if agent is not None:
                agent.current_stance = vote.vote.value

    async def _run_vote_with_replacement(
        self,
        session: ParliamentSession,
        agent: Agent,
        vote_phase: str = "sealed_vote",
    ) -> Vote:
        try:
            return await self._run_vote(session, agent, vote_phase)
        except RuntimeError as exc:
            replacement = self._activate_vote_replacement(session, agent, str(exc))
            self.db.flush()
            return await self._run_vote(session, replacement, f"{vote_phase}_replacement")

    def _activate_vote_replacement(self, session: ParliamentSession, failed_agent: Agent, reason: str) -> Agent:
        failed_agent.status = "vote_failed"
        replacement = next(
            (
                agent
                for agent in session.agents
                if agent.status == "reserve"
                and agent.camp == failed_agent.camp
                and agent.replacement_for_id is None
            ),
            None,
        )
        if replacement is None:
            persona_index = len(session.agents)
            persona = self._reserve_persona(session, persona_index)
            replacement = self._agent(
                session.id,
                session.organization_id,
                session.motion or session.original_question,
                persona,
                failed_agent.camp,
                "support" if failed_agent.camp == Camp.SUPPORT else "oppose",
                55,
                persona_index,
                "active",
            )
            self.db.add(replacement)
            session.agents.append(replacement)
        replacement.status = "active"
        replacement.replacement_for_id = failed_agent.id
        replacement.persona = {
            **(replacement.persona or {}),
            "roster_status": "active",
            "replacement_reason": reason[:500],
            "replacement_for_id": failed_agent.id,
        }
        self.audit(
            session.id,
            "vote.replacement_activated",
            {
                "failed_agent_id": failed_agent.id,
                "replacement_agent_id": replacement.id,
                "camp": failed_agent.camp.value,
                "reason": reason[:500],
            },
        )
        return replacement

    def _clear_temporary_connection(self, session: ParliamentSession) -> None:
        if not session.model_connection_id:
            return
        connection = (
            self.db.query(ModelConnection)
            .filter(
                ModelConnection.id == session.model_connection_id,
                ModelConnection.organization_id == session.organization_id,
                ModelConnection.deleted_at.is_(None),
            )
            .one_or_none()
        )
        if connection is None or not connection.is_temporary:
            return
        connection.encrypted_api_key = encrypt_secret("temporary-key-cleared")
        connection.key_last_four = "****"
        connection.status = "deleted"
        connection.deleted_at = datetime.now(UTC)
        self.audit(
            session.id,
            "model_connection.temporary_cleared",
            {"connection_id": connection.id},
        )

    async def _run_vote(self, session: ParliamentSession, agent: Agent, vote_phase: str = "sealed_vote") -> Vote:
        payload = {
            "session_id": session.id,
            "motion": session.motion,
            "agent": self._agent_payload(agent),
            "round_summaries": [round_item.summary for round_item in session.rounds],
            "workflow_epoch": session.workflow_epoch,
            "context_scope": {"agent_id": agent.id, "phase": vote_phase},
            "vote_phase": vote_phase,
        }
        raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
        payload["context_hash"] = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        payload["context_snapshot_id"] = f"ctx_{payload['context_hash'][:16]}"
        result = await self.gateway.complete_json("vote", payload)
        vote = result["vote"]
        if vote not in {"support", "oppose"}:
            vote = "support"
        sealed_payload = encrypt_secret(json.dumps(result, ensure_ascii=False, sort_keys=True))
        return Vote(
            session_id=session.id,
            organization_id=session.organization_id,
            agent_id=agent.id,
            vote=VoteChoice(vote),
            confidence=result["confidence"],
            top_reasons=result["top_reasons"][:3],
            largest_uncertainty=result["largest_uncertainty"],
            conditions_to_reverse_vote=result["conditions_to_reverse_vote"],
            sealed=True,
            sealed_payload=sealed_payload,
            idempotency_key=f"{session.id}:vote:{agent.id}:{vote_phase}:epoch:{session.workflow_epoch}",
        )

    def add_intervention(self, session: ParliamentSession, action_type: str, payload: dict[str, Any]) -> Intervention:
        item = Intervention(
            session_id=session.id,
            organization_id=session.organization_id,
            action_type=action_type,
            payload=payload,
        )
        self.db.add(item)
        if action_type == "extend_round":
            session.planned_rounds = min(9, session.planned_rounds + int(payload.get("rounds", 1)))
        if action_type == "pause" and session.status != SessionStatus.PAUSED:
            session.workflow_epoch += 1
            transition(session, SessionStatus.PAUSED)
        if action_type == "resume" and session.status == SessionStatus.PAUSED:
            session.workflow_epoch += 1
            session.status = SessionStatus(session.previous_status or SessionStatus.USER_DECISION)
        if action_type == "early_vote":
            transition(session, SessionStatus.USER_DECISION)
        if action_type == "exclude_evidence":
            evidence_code = str(payload.get("evidence_code") or "")
            evidence_id = str(payload.get("evidence_id") or "")
            for item in session.evidence_items:
                if item.id == evidence_id or item.evidence_code == evidence_code:
                    item.excluded = True
        self.audit(session.id, f"intervention.{action_type}", payload)
        self.db.commit()
        self.db.refresh(item)
        return item

    def delete_session(self, session: ParliamentSession) -> None:
        settings = get_settings()
        removed_files: list[str] = []
        self._clear_temporary_connection(session)
        for report in session.reports:
            if report.pdf_path:
                path = Path(report.pdf_path)
                if path.exists() and path.is_file():
                    _unlink_file(path)
                    removed_files.append(str(path))
        for path in settings.uploads_dir.glob(f"{session.id}_*"):
            if path.is_file():
                _unlink_file(path)
                removed_files.append(str(path))
        self.db.add(
            AuditLog(
                session_id=session.id,
                organization_id=session.organization_id,
                action="session.deleted",
                payload={"removed_files": removed_files},
            )
        )
        self.db.query(AgentStatement).filter(AgentStatement.session_id == session.id).delete(synchronize_session=False)
        self.db.query(Vote).filter(Vote.session_id == session.id).delete(synchronize_session=False)
        self.db.query(Round).filter(Round.session_id == session.id).delete(synchronize_session=False)
        self.db.query(Intervention).filter(Intervention.session_id == session.id).delete(synchronize_session=False)
        self.db.query(EvidenceItem).filter(EvidenceItem.session_id == session.id).delete(synchronize_session=False)
        self.db.query(Report).filter(Report.session_id == session.id).delete(synchronize_session=False)
        self.db.query(ModelCall).filter(ModelCall.session_id == session.id).delete(synchronize_session=False)
        self.db.query(Agent).filter(Agent.session_id == session.id).delete(synchronize_session=False)
        self.db.query(ParliamentSession).filter(ParliamentSession.id == session.id).delete(synchronize_session=False)
        self.db.commit()

    def _agent_payload(self, agent: Agent) -> dict[str, Any]:
        return {
            "id": agent.id,
            "name": agent.name,
            "camp": agent.camp.value,
            "domain": agent.domain,
            "objective": agent.objective,
            "bias_to_avoid": agent.bias_to_avoid,
            "evidence_standard": agent.evidence_standard,
            "initial_stance": agent.initial_stance,
            "current_stance": agent.current_stance,
            "confidence": agent.confidence,
            "persona": agent.persona,
            "skill_prompt": agent.skill_prompt,
        }

    def audit(self, session_id: str | None, action: str, payload: dict[str, Any]) -> None:
        organization_id = "default"
        if session_id:
            session = self.db.get(ParliamentSession, session_id)
            if session is not None:
                organization_id = session.organization_id
        self.db.add(AuditLog(session_id=session_id, organization_id=organization_id, action=action, payload=payload))


def load_session(db: Session, session_id: str) -> ParliamentSession:
    session = (
        db.query(ParliamentSession)
        .options(
            selectinload(ParliamentSession.agents),
            selectinload(ParliamentSession.evidence_items),
            selectinload(ParliamentSession.rounds).selectinload(Round.statements),
            selectinload(ParliamentSession.votes),
            selectinload(ParliamentSession.reports),
        )
        .filter(ParliamentSession.id == session_id)
        .one_or_none()
    )
    if session is None:
        raise ValueError("session not found")
    return session
