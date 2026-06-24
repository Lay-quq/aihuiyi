from __future__ import annotations

from collections import Counter
from io import BytesIO
from pathlib import Path

from markdown import markdown
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.entities import AgentStatement, ModelCall, ParliamentSession, Report, Vote, VoteChoice


def build_report(db: Session, session: ParliamentSession) -> Report:
    evidence_validation = _validate_evidence_references(db, session)
    votes = db.query(Vote).filter(Vote.session_id == session.id).all()
    agents_by_id = {agent.id: agent for agent in session.agents}
    vote_validation = _validate_vote_consistency(votes, agents_by_id)
    vote_tally = _vote_tally(votes, agents_by_id)
    counts = vote_tally["final_counts"]
    ordinary_counts = vote_tally["ordinary_counts"]
    chair_vote = vote_tally["chair_vote"]
    winner = VoteChoice.SUPPORT.value if counts[VoteChoice.SUPPORT.value] > counts[VoteChoice.OPPOSE.value] else VoteChoice.OPPOSE.value
    winner_label = "议案获得通过" if winner == "support" else "议案未获通过"
    winner_votes = [vote for vote in votes if vote.vote.value == winner]
    loser_votes = [vote for vote in votes if vote.vote.value != winner]
    winner_reasons = _unique_lines(
        reason for vote in winner_votes for reason in (vote.top_reasons or [])
    )
    loser_objections = _unique_lines(
        reason for vote in loser_votes for reason in (vote.top_reasons or [])
    )
    if not winner_reasons:
        winner_reasons = _round_arguments(session, winner)
    if not loser_objections:
        loser_objections = _round_arguments(session, "oppose" if winner == "support" else "support")
    leading_reason = winner_reasons[0] if winner_reasons else "获胜方理由来自各代理投票理由和轮次发言。"
    first_paragraph = (
        f"**议会最终结论：{winner_label}。** "
        f"普通议员投票为 {ordinary_counts['support']} 名支持、{ordinary_counts['oppose']} 名反对。"
        f"{_chair_decision_sentence(chair_vote)}"
        f"获胜方核心理由是：{leading_reason}"
    )
    round_lines = []
    cross_exam_lines = []
    repeated_cluster_lines = []
    for item in sorted(session.rounds, key=lambda r: r.number):
        round_lines.append(
            f"| {item.number} | {item.objective} | {item.summary.get('strongest_support_argument', '')} | "
            f"{item.summary.get('strongest_opposition_argument', '')} | {', '.join(item.summary.get('stance_changes', [])) or '无'} |"
        )
        cross_exam_lines.append(
            f"| {item.number} | {_markdown_cell('; '.join(item.summary.get('accepted_opposing_points', [])) or '无')} | "
            f"{_markdown_cell('; '.join(item.summary.get('rejected_opposing_points', [])) or '无')} | "
            f"{_markdown_cell('; '.join(item.summary.get('next_round_focus', [])) or '无')} |"
        )
        for cluster in item.summary.get("repeated_opinion_clusters", []) or []:
            repeated_cluster_lines.append(
                f"| {item.number} | {_markdown_cell(cluster.get('claim', ''))} | "
                f"{cluster.get('count', 0)} | {_markdown_cell(', '.join(cluster.get('agents', [])))} | "
                f"{_markdown_cell(cluster.get('required_new_angle', '下一轮必须提出新角度。'))} |"
            )
    vote_lines = []
    for vote in votes:
        agent = agents_by_id[vote.agent_id]
        changed = "是" if agent.initial_stance != vote.vote.value else "否"
        vote_type = "议长决定票" if agent.camp.value == "chair" and vote_tally["ordinary_tied"] else "普通票"
        vote_lines.append(
            f"| {agent.name} | {vote_type} | {agent.initial_stance} | {vote.vote.value} | {vote.confidence} | {changed} |"
        )
    evidence_lines = []
    for item in session.evidence_items:
        if item.excluded:
            continue
        locator = item.locator or {}
        location = f"{locator.get('start_line', 0)}-{locator.get('end_line', 0)}"
        evidence_lines.append(
            f"| <a id=\"{_evidence_anchor(item.evidence_code)}\"></a>{item.evidence_code} | "
            f"{item.source_type} | {_markdown_cell(item.source_name)} | {location} | {item.content_hash[:12]} |"
        )
    reference_lines = _statement_reference_lines(db, session, agents_by_id)
    fact_evidence_lines = _fact_evidence_lines(session, evidence_validation)
    cost_summary = cost_summary_for_session(db, session.id)
    markdown_body = "\n".join(
        [
            first_paragraph,
            "",
            "## 投票结果",
            f"- 普通票：支持 {ordinary_counts['support']}，反对 {ordinary_counts['oppose']}",
            f"- 议长决定票：{chair_vote.vote.value if chair_vote else '未使用'}",
            "| 代理 | 类型 | 初始立场 | 最终投票 | 置信度 | 是否改变立场 |",
            "|---|---|---|---|---:|---|",
            *vote_lines,
            "",
            "## 获胜方最强理由",
            *_bullets(winner_reasons[:5]),
            "",
            "## 失败方最强异议",
            *_bullets(loser_objections[:5] or ["失败方没有形成可提取的明确异议。"]),
            "",
            "## 多轮议会纪要",
            "| 轮次 | 核心争点 | 正方主要观点 | 反方主要观点 | 变化 |",
            "|---:|---|---|---|---|",
            *round_lines,
            "",
            "## 交叉质询与观点变化",
            "| 轮次 | 接受或部分接受的反方观点 | 拒绝或保留的反方观点 | 下一轮重点 |",
            "|---:|---|---|---|",
            *cross_exam_lines,
            "",
            "## 重复观点聚类",
            "| 轮次 | 重复观点 | 次数 | 涉及代理 | 下一步要求 |",
            "|---:|---|---:|---|---|",
            *(repeated_cluster_lines or ["| - | 未发现需要聚类的重复观点 | 0 | - | - |"]),
            "",
            "## 共识与未决问题",
            "- 共识：需要将结论转化为可追踪行动。",
            "- 未决：外部证据质量和执行资源仍需复核。",
            "",
            "## 关键事实与证据跳转",
            *(fact_evidence_lines or ["- 本次会议没有可跳转的外部证据。"]),
            "",
            "## 行动建议",
            "- 明确负责人类型、前置条件、完成标准、风险和停止条件。",
            "- 在首个复盘节点重新检查少数派意见是否成真。",
            "",
            "## 少数派意见",
            "- 少数派风险不得从执行计划中删除，应作为监控项进入后续复盘。",
            "",
            "## 成本与调用统计",
            f"- 模型调用次数：{cost_summary['call_count']} 次",
            f"- Token 估算：输入 {cost_summary['prompt_tokens']}，输出 {cost_summary['completion_tokens']}，合计 {cost_summary['total_tokens']}",
            f"- 成本：{cost_summary['spent_cents']} / {session.budget_cents} 分",
            "| 阶段 | 调用 | 成功 | 失败 | 输入Token | 输出Token | 总Token | 成本(分) |",
            "|---|---:|---:|---:|---:|---:|---:|---:|",
            *_cost_stage_lines(cost_summary),
            "",
            "## 发言证据引用链",
            "| 轮次 | 代理 | 立场 | 证据编号 | 发言摘要 |",
            "|---:|---|---|---|---|",
            *(reference_lines or ["| - | - | - | 无 | 本次会议没有外部证据引用。 |"]),
            "",
            "## 证据索引",
            "| 编号 | 类型 | 来源 | 行范围 | 内容哈希 |",
            "|---|---|---|---|---|",
            *(evidence_lines or ["| 无 | - | 本次会议未提供外部证据 | - | - |"]),
        ]
    )
    report = Report(
        session_id=session.id,
        organization_id=session.organization_id,
        version=len(session.reports) + 1,
        first_paragraph=first_paragraph,
        markdown=markdown_body,
        generation_log={
            "html_preview_chars": len(markdown(markdown_body)),
            "evidence_codes": [item.evidence_code for item in session.evidence_items if not item.excluded],
            "evidence_reference_validation": evidence_validation,
            "vote_consistency_validation": vote_validation,
            "vote_tally": _serializable_vote_tally(vote_tally),
            "excluded_evidence_count": len([item for item in session.evidence_items if item.excluded]),
            "cost_summary": cost_summary,
            "repeated_opinion_clusters": [
                cluster
                for round_item in session.rounds
                for cluster in (round_item.summary.get("repeated_opinion_clusters", []) or [])
            ],
        },
    )
    db.add(report)
    db.flush()
    report.pdf_path = str(write_pdf(report.id, markdown_body))
    return report


def _unique_lines(items) -> list[str]:
    lines: list[str] = []
    for item in items:
        text = str(item).strip()
        if text and text not in lines:
            lines.append(text)
    return lines


def _vote_tally(votes: list[Vote], agents_by_id: dict[str, object]) -> dict:
    ordinary_votes = [
        vote
        for vote in votes
        if _agent_camp(agents_by_id, vote.agent_id) != "chair"
    ]
    chair_votes = [
        vote
        for vote in votes
        if _agent_camp(agents_by_id, vote.agent_id) == "chair"
    ]
    ordinary_counts = Counter(vote.vote.value for vote in ordinary_votes)
    ordinary_tied = bool(ordinary_votes) and ordinary_counts[VoteChoice.SUPPORT.value] == ordinary_counts[VoteChoice.OPPOSE.value]
    chair_vote = chair_votes[0] if chair_votes else None
    if ordinary_tied and chair_vote is None:
        raise ValueError("REPORT_VALIDATION_FAILED: tied ordinary vote requires chair deciding vote")
    if len(chair_votes) > 1:
        raise ValueError("REPORT_VALIDATION_FAILED: multiple chair deciding votes")
    final_counts = Counter(ordinary_counts)
    if ordinary_tied and chair_vote is not None:
        final_counts[chair_vote.vote.value] += 1
    return {
        "ordinary_counts": ordinary_counts,
        "final_counts": final_counts,
        "ordinary_tied": ordinary_tied,
        "chair_vote": chair_vote if ordinary_tied else None,
    }


def _validate_vote_consistency(votes: list[Vote], agents_by_id: dict[str, object]) -> dict[str, int]:
    seen_agents: set[str] = set()
    for vote in votes:
        agent = agents_by_id.get(vote.agent_id)
        if agent is None:
            raise ValueError("REPORT_VALIDATION_FAILED: vote references missing agent")
        if vote.agent_id in seen_agents:
            raise ValueError("REPORT_VALIDATION_FAILED: duplicate effective vote for agent")
        seen_agents.add(vote.agent_id)
        if vote.sealed or vote.revealed_at is None:
            raise ValueError("REPORT_VALIDATION_FAILED: report cannot include sealed vote")
        if getattr(agent, "status", "") == "vote_failed":
            raise ValueError("REPORT_VALIDATION_FAILED: failed original agent cannot keep effective vote")
        if getattr(agent, "current_stance", "") != vote.vote.value:
            raise ValueError("REPORT_VALIDATION_FAILED: agent final stance does not match final vote")
        if not vote.top_reasons:
            raise ValueError("REPORT_VALIDATION_FAILED: vote is missing traceable reasons")
        if not vote.conditions_to_reverse_vote:
            raise ValueError("REPORT_VALIDATION_FAILED: vote is missing reversal conditions")
        if vote.confidence < 0 or vote.confidence > 100:
            raise ValueError("REPORT_VALIDATION_FAILED: vote confidence is outside 0-100")
    return {"vote_count": len(votes), "unique_agent_vote_count": len(seen_agents)}


def _agent_camp(agents_by_id: dict[str, object], agent_id: str) -> str:
    agent = agents_by_id.get(agent_id)
    if agent is None:
        raise ValueError("REPORT_VALIDATION_FAILED: vote references missing agent")
    return getattr(agent, "camp").value


def _chair_decision_sentence(chair_vote: Vote | None) -> str:
    if chair_vote is None:
        return "本次未使用议长决定票。"
    label = "支持" if chair_vote.vote.value == VoteChoice.SUPPORT.value else "反对"
    return f"普通票平票，议长决定票为{label}。"


def _serializable_vote_tally(vote_tally: dict) -> dict:
    chair_vote = vote_tally["chair_vote"]
    return {
        "ordinary_support": vote_tally["ordinary_counts"][VoteChoice.SUPPORT.value],
        "ordinary_oppose": vote_tally["ordinary_counts"][VoteChoice.OPPOSE.value],
        "ordinary_tied": vote_tally["ordinary_tied"],
        "chair_deciding_vote": chair_vote.vote.value if chair_vote else None,
        "final_support": vote_tally["final_counts"][VoteChoice.SUPPORT.value],
        "final_oppose": vote_tally["final_counts"][VoteChoice.OPPOSE.value],
    }


def _validate_evidence_references(db: Session, session: ParliamentSession) -> dict[str, list[str] | int]:
    active_codes = {item.evidence_code for item in session.evidence_items if not item.excluded}
    excluded_codes = {item.evidence_code for item in session.evidence_items if item.excluded}
    for item in session.evidence_items:
        if item.excluded:
            continue
        locator = item.locator or {}
        start_line = int(locator.get("start_line") or 0)
        end_line = int(locator.get("end_line") or 0)
        start_char = int(locator.get("start_char") or 0)
        end_char = int(locator.get("end_char") or 0)
        page_start = int(locator.get("page_start") or 0)
        page_end = int(locator.get("page_end") or 0)
        page_count = int(locator.get("page_count") or 0)
        paragraph_start = int(locator.get("paragraph_start") or 0)
        paragraph_end = int(locator.get("paragraph_end") or 0)
        paragraph_count = int(locator.get("paragraph_count") or 0)
        if not item.evidence_code or not item.content_hash:
            raise ValueError("REPORT_VALIDATION_FAILED: evidence item is missing code or content hash")
        if not locator.get("source_name") or start_line < 1 or end_line < start_line or start_char < 0 or end_char < start_char:
            raise ValueError(f"REPORT_VALIDATION_FAILED: invalid locator for evidence {item.evidence_code}")
        if locator.get("locator_unit") == "page" and (
            page_start < 1 or page_end < page_start or page_count < page_end
        ):
            raise ValueError(f"REPORT_VALIDATION_FAILED: invalid page locator for evidence {item.evidence_code}")
        if locator.get("locator_unit") == "paragraph" and (
            paragraph_start < 1 or paragraph_end < paragraph_start or paragraph_count < paragraph_end
        ):
            raise ValueError(f"REPORT_VALIDATION_FAILED: invalid paragraph locator for evidence {item.evidence_code}")

    statements = db.query(AgentStatement).filter(AgentStatement.session_id == session.id).all()
    referenced_codes: list[str] = []
    invalid_codes: list[str] = []
    excluded_references: list[str] = []
    for statement in statements:
        structured = statement.structured_output or {}
        codes = structured.get("referenced_evidence_codes") or []
        if not isinstance(codes, list):
            codes = [codes]
        for raw_code in codes:
            code = str(raw_code).strip()
            if not code:
                continue
            referenced_codes.append(code)
            if code in excluded_codes:
                excluded_references.append(code)
            elif code not in active_codes:
                invalid_codes.append(code)
    if invalid_codes:
        raise ValueError(
            "REPORT_VALIDATION_FAILED: unknown evidence references: "
            + ", ".join(sorted(set(invalid_codes)))
        )
    if excluded_references:
        raise ValueError(
            "REPORT_VALIDATION_FAILED: excluded evidence was referenced: "
            + ", ".join(sorted(set(excluded_references)))
        )
    if active_codes and statements and not referenced_codes:
        raise ValueError("REPORT_VALIDATION_FAILED: statements did not cite available evidence")
    return {
        "active_evidence_count": len(active_codes),
        "statement_count": len(statements),
        "referenced_evidence_codes": sorted(set(referenced_codes)),
    }


def _round_arguments(session: ParliamentSession, side: str) -> list[str]:
    key = "strongest_support_argument" if side == "support" else "strongest_opposition_argument"
    return _unique_lines(round_item.summary.get(key, "") for round_item in session.rounds)


def _statement_reference_lines(
    db: Session,
    session: ParliamentSession,
    agents_by_id: dict[str, object],
) -> list[str]:
    round_numbers = {round_item.id: round_item.number for round_item in session.rounds}
    statements = (
        db.query(AgentStatement)
        .filter(AgentStatement.session_id == session.id)
        .order_by(AgentStatement.created_at.asc())
        .all()
    )
    lines: list[str] = []
    for statement in statements:
        structured = statement.structured_output or {}
        codes = structured.get("referenced_evidence_codes") or []
        if not isinstance(codes, list):
            codes = [codes]
        clean_codes = [str(code).strip() for code in codes if str(code).strip()]
        if not clean_codes:
            continue
        agent = agents_by_id.get(statement.agent_id)
        agent_name = getattr(agent, "name", "未知代理")
        position = str(structured.get("position") or statement.camp.value)
        summary = _markdown_cell(statement.public_statement[:120])
        lines.append(
            f"| {round_numbers.get(statement.round_id, '-')} | {_markdown_cell(agent_name)} | "
            f"{_markdown_cell(position)} | {', '.join(_evidence_link(code) for code in clean_codes)} | {summary} |"
        )
    return lines


def _fact_evidence_lines(
    session: ParliamentSession,
    evidence_validation: dict[str, list[str] | int],
) -> list[str]:
    referenced = set(evidence_validation.get("referenced_evidence_codes") or [])
    lines: list[str] = []
    for item in session.evidence_items:
        if item.excluded or item.evidence_code not in referenced:
            continue
        locator = item.locator or {}
        location = f"{locator.get('source_name', item.source_name)}:{locator.get('start_line', 0)}-{locator.get('end_line', 0)}"
        lines.append(
            f"- {_evidence_link(item.evidence_code)}：{_markdown_cell(item.content_summary)}"
            f"（来源定位：{_markdown_cell(location)}，哈希：{item.content_hash[:12]}）"
        )
    return lines


def _evidence_link(evidence_code: str) -> str:
    code = _markdown_cell(evidence_code)
    return f"[{code}](#{_evidence_anchor(code)})"


def _evidence_anchor(evidence_code: str) -> str:
    safe = "".join(ch.lower() if ch.isalnum() else "-" for ch in str(evidence_code))
    return f"evidence-{safe.strip('-')}"


def _markdown_cell(value: object) -> str:
    return " ".join(str(value).replace("|", "/").split())


def _bullets(items: list[str]) -> list[str]:
    return [f"- {item}" for item in items]


def cost_summary_for_session(db: Session, session_id: str) -> dict[str, object]:
    calls = db.query(ModelCall).filter(ModelCall.session_id == session_id).all()
    prompt_tokens = sum(call.prompt_tokens for call in calls)
    completion_tokens = sum(call.completion_tokens for call in calls)
    spent_cents = sum(call.cost_cents for call in calls)
    by_stage: dict[str, dict[str, object]] = {}
    for call in calls:
        purpose = call.purpose or "unknown"
        stage = by_stage.setdefault(
            purpose,
            {
                "purpose": purpose,
                "label": _cost_stage_label(purpose),
                "call_count": 0,
                "success_count": 0,
                "failure_count": 0,
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "total_tokens": 0,
                "spent_cents": 0,
                "reserved_cents": 0,
            },
        )
        stage["call_count"] = int(stage["call_count"]) + 1
        stage["success_count"] = int(stage["success_count"]) + (1 if call.success else 0)
        stage["failure_count"] = int(stage["failure_count"]) + (0 if call.success else 1)
        stage["prompt_tokens"] = int(stage["prompt_tokens"]) + call.prompt_tokens
        stage["completion_tokens"] = int(stage["completion_tokens"]) + call.completion_tokens
        stage["total_tokens"] = int(stage["total_tokens"]) + call.prompt_tokens + call.completion_tokens
        stage["spent_cents"] = int(stage["spent_cents"]) + call.cost_cents
        stage["reserved_cents"] = int(stage["reserved_cents"]) + call.reserved_cents
    return {
        "call_count": len(calls),
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": prompt_tokens + completion_tokens,
        "spent_cents": spent_cents,
        "by_stage": sorted(by_stage.values(), key=lambda item: str(item["purpose"])),
    }


def _cost_stage_label(purpose: str) -> str:
    labels = {
        "frame_motion": "议案生成",
        "generate_roster": "代理生成",
        "regenerate_persona": "重复角色修复",
        "agent_statement": "审议发言",
        "vote": "密封投票",
    }
    return labels.get(purpose, purpose)


def _cost_stage_lines(cost_summary: dict[str, object]) -> list[str]:
    stages = cost_summary.get("by_stage")
    if not isinstance(stages, list) or not stages:
        return ["| 无 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |"]
    lines = []
    for stage in stages:
        if not isinstance(stage, dict):
            continue
        lines.append(
            "| "
            f"{_markdown_cell(stage.get('label', stage.get('purpose', '未知')))} | "
            f"{int(stage.get('call_count', 0))} | "
            f"{int(stage.get('success_count', 0))} | "
            f"{int(stage.get('failure_count', 0))} | "
            f"{int(stage.get('prompt_tokens', 0))} | "
            f"{int(stage.get('completion_tokens', 0))} | "
            f"{int(stage.get('total_tokens', 0))} | "
            f"{int(stage.get('spent_cents', 0))} |"
        )
    return lines or ["| 无 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |"]


def write_pdf(report_id: str, markdown_body: str) -> Path:
    settings = get_settings()
    path = settings.reports_dir / f"{report_id}.pdf"
    buffer = BytesIO()
    c = canvas.Canvas(buffer, pagesize=A4)
    _, height = A4
    y = height - 48
    c.setFont("Helvetica", 10)
    for line in markdown_body.splitlines():
        safe_line = line.encode("utf-8", errors="replace").decode("utf-8")
        c.drawString(36, y, safe_line[:110])
        y -= 16
        if y < 48:
            c.showPage()
            c.setFont("Helvetica", 10)
            y = height - 48
    c.save()
    path.write_bytes(buffer.getvalue())
    return path
