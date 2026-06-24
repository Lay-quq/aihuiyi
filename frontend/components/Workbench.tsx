"use client";

import gsap from "gsap";
import {
  BookOpen,
  Crown,
  FileUp,
  Gavel,
  KeyRound,
  Pause,
  Play,
  RefreshCcw,
  ScrollText,
  ShieldCheck,
  Sparkles,
  Swords,
  Vote,
  Download,
  CheckCircle2
} from "lucide-react";
import Link from "next/link";
import type { CSSProperties, ReactNode } from "react";
import { useEffect, useMemo, useRef, useState } from "react";
import { api, ModelConnection, Replay, Session, SessionReview, VoteRecord } from "@/lib/api";

const defaultQuestion = "公司是否应该在未来一年进入东南亚市场，并以六个月试点作为第一阶段？";
const defaultBackground = "市场增长明确，但当地合规成本、获客成本和团队招聘能力仍需验证。";

type LayerKey = "setup" | "background" | "chamber" | "roles" | "report";

const layers: Array<{ key: LayerKey; title: string; desc: string; icon: ReactNode }> = [
  { key: "setup", title: "开局", desc: "议题与模型", icon: <Gavel size={16} /> },
  { key: "background", title: "背景", desc: "资料与文件", icon: <BookOpen size={16} /> },
  { key: "chamber", title: "议场", desc: "轮次发言", icon: <Swords size={16} /> },
  { key: "roles", title: "角色", desc: "卡牌与记录", icon: <ScrollText size={16} /> },
  { key: "report", title: "结算", desc: "投票报告", icon: <Vote size={16} /> }
];

export function Workbench() {
  const rootRef = useRef<HTMLElement | null>(null);
  const busyRef = useRef(false);
  const [activeLayer, setActiveLayer] = useState<LayerKey>("setup");
  const [question, setQuestion] = useState(defaultQuestion);
  const [agentCount, setAgentCount] = useState(7);
  const [rounds, setRounds] = useState(3);
  const [budgetCents, setBudgetCents] = useState(1200);
  const [backgroundInfo, setBackgroundInfo] = useState(defaultBackground);
  const [motionDraft, setMotionDraft] = useState("");
  const [urlName, setUrlName] = useState("联网检索摘要");
  const [urlValue, setUrlValue] = useState("");
  const [urlSummary, setUrlSummary] = useState("");
  const [interventionText, setInterventionText] = useState("");
  const [interventionType, setInterventionType] = useState("add_question");
  const [notice, setNotice] = useState<string | null>(null);
  const [uploadName, setUploadName] = useState<string | null>(null);
  const [connections, setConnections] = useState<ModelConnection[]>([]);
  const [modelConnectionId, setModelConnectionId] = useState("");
  const [delegateModelId, setDelegateModelId] = useState("");
  const [chairModelId, setChairModelId] = useState("");
  const [session, setSession] = useState<Session | null>(null);
  const [replay, setReplay] = useState<Replay | null>(null);
  const [sessionReviews, setSessionReviews] = useState<SessionReview[]>([]);
  const [selectedAgentId, setSelectedAgentId] = useState<string | null>(null);
  const [activeStatementIndex, setActiveStatementIndex] = useState(0);
  const [pendingSpeakerIndex, setPendingSpeakerIndex] = useState(0);
  const [busy, setBusy] = useState(false);
  const [busyLabel, setBusyLabel] = useState<string | null>(null);
  const [autoPlayStatements, setAutoPlayStatements] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const selectedConnection = connections.find((item) => item.id === modelConnectionId);
  const latestRound = replay?.rounds.at(-1);
  const latestStatements = latestRound?.statements ?? [];
  const roundRunning = session?.status === "ROUND_RUNNING" || Boolean(busyLabel?.includes("发言"));
  const activeStatement = latestStatements[activeStatementIndex % Math.max(latestStatements.length, 1)];
  const agents = replay?.agents ?? [];
  const activeAgents = agents.filter((agent) => agent.status !== "reserve");
  const reserveAgents = agents.filter((agent) => agent.status === "reserve");
  const pendingAgent = roundRunning && !latestStatements.length ? activeAgents[pendingSpeakerIndex % Math.max(activeAgents.length, 1)] : undefined;
  const activeAgentId = activeStatement?.agent_id ?? pendingAgent?.id ?? selectedAgentId;
  const selectedAgent = agents.find((agent) => agent.id === selectedAgentId);
  const rosterReview = session?.structured_motion?.roster_diversity_review as Record<string, unknown> | undefined;
  const activeAgent = agents.find((agent) => agent.id === activeAgentId);
  const selectedAgentStatement = latestStatements.find((statement) => statement.agent_id === selectedAgentId);
  const selectedAgentOpening = selectedAgentStatement?.structured_output?.opening as { main_claim?: string; arguments?: Array<{ claim?: string; basis?: string }> } | undefined;
  const evidenceItems = replay?.evidence ?? [];
  const voteRecords = (replay?.votes ?? []) as VoteRecord[];
  const hasModelConnection = Boolean(modelConnectionId);
  const reportGenerated = Boolean(replay?.report);
  const votesRevealed = reportGenerated || session?.status === "COMPLETED" || session?.status === "REPORTING";
  const revealedVoteRecords = votesRevealed ? voteRecords : [];
  const userStatus = sessionStatusView(session);
  const progress = sessionProgress(session, reportGenerated);
  const nextAction = nextActionView(session, {
    hasModelConnection,
    hasEvidence: evidenceItems.length > 0,
    hasMotionDraft: Boolean(motionDraft.trim()),
    reportGenerated,
    busy,
  });
  const expectedVoters = activeAgents.filter((agent) => agent.camp !== "chair").length;
  const voteProgressLabel = revealedVoteRecords.length
    ? `已揭票 ${revealedVoteRecords.length}/${Math.max(expectedVoters, revealedVoteRecords.length)}`
    : session?.status === "VOTING"
      ? "正在收票，仅显示完成进度"
      : "尚未开始投票";
  const estimatedCalls = estimatedCallCount(agentCount, rounds);
  const estimatedCost = estimatedCostRangeCents(agentCount, rounds);
  const estimatedTokens = estimatedTokenRange(agentCount, rounds);
  const budgetRiskLabel = budgetCents < estimatedCost.low
    ? `预算可能不足，至少建议 ${estimatedCost.low} 分`
    : budgetCents < estimatedCost.high
      ? "预算接近上限，复杂上下文可能中途暂停"
      : "预算覆盖当前估算区间";
  const costStages = session?.cost_by_stage ?? [];
  const canStartRound = Boolean(
    session &&
    !reportGenerated &&
    !busy &&
    session.current_round < session.planned_rounds &&
    ["ROSTER_CREATED", "ROUND_REVIEW", "USER_DECISION", "FAILED_RETRYABLE"].includes(session.status)
  );
  const canStartVote = Boolean(
    session && !reportGenerated && ["ROUND_REVIEW", "USER_DECISION"].includes(session.status)
  );

  const tableAgents = useMemo(() => {
    return activeAgents.map((agent, index) => ({
      ...agent,
      alias: agent.camp === "chair" ? "议长" : agent.name,
      avatarStyle: avatarStyleFromAgent(agent, index),
      seatStyle: seatStyle(index, activeAgents.length)
    }));
  }, [activeAgents]);

  useEffect(() => {
    const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (reduceMotion || !rootRef.current) return;

    const ctx = gsap.context(() => {
      const timeline = gsap.timeline({ defaults: { ease: "power2.out" } });
      timeline.fromTo(".layer-stage", { autoAlpha: 0, y: 12 }, { autoAlpha: 1, y: 0, duration: 0.26 });
      timeline.from(".layer-card", { autoAlpha: 0, y: 14, stagger: 0.055, duration: 0.24 }, "-=0.08");
      const seats = gsap.utils.toArray(".seat-token");
      if (seats.length) {
        timeline.from(seats, { autoAlpha: 0, y: 12, scale: 0.92, stagger: { each: 0.035, from: "center" }, duration: 0.22 }, "-=0.12");
      }
    }, rootRef);

    return () => ctx.revert();
  }, [activeLayer, agents.length]);

  useEffect(() => {
    api.listModelConnections()
      .then((items) => {
        setConnections(items);
        const firstActive = items.find((item) => item.status === "active") ?? items[0];
        if (firstActive) {
          setModelConnectionId(firstActive.id);
          const defaultModel = firstActive.default_model_id ?? firstActive.models[0]?.provider_model_id ?? "";
          setDelegateModelId(defaultModel);
          setChairModelId(defaultModel);
        }
      })
      .catch(() => setConnections([]));
    api.sessionReviews()
      .then(setSessionReviews)
      .catch(() => setSessionReviews([]));
  }, []);

  useEffect(() => {
    if (session?.motion) setMotionDraft(session.motion);
  }, [session?.motion]);

  useEffect(() => {
    setActiveStatementIndex(0);
  }, [latestRound?.id]);

  useEffect(() => {
    if (!autoPlayStatements || busy || activeLayer !== "chamber" || latestStatements.length <= 1) return;
    const timer = window.setInterval(() => {
      setActiveStatementIndex((index) => Math.min(index + 1, latestStatements.length - 1));
    }, 8200);
    return () => window.clearInterval(timer);
  }, [activeLayer, autoPlayStatements, busy, latestStatements.length, latestRound?.id]);

  useEffect(() => {
    if (!roundRunning || activeLayer !== "chamber" || latestStatements.length || !activeAgents.length) return;
    const timer = window.setInterval(() => {
      setPendingSpeakerIndex((index) => (index + 1) % activeAgents.length);
    }, 1100);
    return () => window.clearInterval(timer);
  }, [activeAgents.length, activeLayer, latestStatements.length, roundRunning]);

  useEffect(() => {
    if (session?.status !== "ROUND_RUNNING") return;
    const timer = window.setInterval(() => {
      api.replay(session.id)
        .then((nextReplay) => {
          setReplay(nextReplay);
          setSession(nextReplay.session);
          if (nextReplay.session.status !== "ROUND_RUNNING") {
            setNotice("轮次已完成，正在播放发言");
            setAutoPlayStatements(true);
          }
        })
        .catch(() => undefined);
    }, 3000);
    return () => window.clearInterval(timer);
  }, [session?.id, session?.status]);

  async function runStep(
    action: () => Promise<unknown>,
    nextLayer?: LayerKey,
    successMessage = "操作成功",
    loadingMessage = "处理中..."
  ) {
    if (busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    setBusyLabel(loadingMessage);
    setError(null);
    setNotice(null);
    try {
      await action();
      if (session?.id) {
        const nextReplay = await api.replay(session.id);
        setReplay(nextReplay);
        setSession(nextReplay.session);
      }
      if (nextLayer) setActiveLayer(nextLayer);
      setNotice(successMessage);
      if (successMessage.includes("报告")) {
        api.sessionReviews().then(setSessionReviews).catch(() => undefined);
      }
    } catch (err) {
      if (session?.id) {
        try {
          const nextReplay = await api.replay(session.id);
          setReplay(nextReplay);
          setSession(nextReplay.session);
          if (nextReplay.rounds.at(-1)?.statements.length) {
            setAutoPlayStatements(true);
            setNotice("已恢复最新轮次发言");
            return;
          }
        } catch {
          // Keep the original operation error below.
        }
      }
      setError(userMessageForError(err, "操作失败"));
    } finally {
      busyRef.current = false;
      setBusy(false);
      setBusyLabel(null);
    }
  }

  function startRoundFromChamber() {
    if (!session || !canStartRound) return;
    setAutoPlayStatements(true);
    setPendingSpeakerIndex(0);
    setActiveStatementIndex(0);
    runStep(async () => api.startRound(session.id), undefined, "轮次已完成，正在播放发言", "模型正在依次发言...");
  }

  async function openReview(sessionId: string) {
    if (busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    setBusyLabel("正在载入议会回顾...");
    setError(null);
    setNotice(null);
    try {
      const nextReplay = await api.replay(sessionId);
      setReplay(nextReplay);
      setSession(nextReplay.session);
      setMotionDraft(nextReplay.session.motion ?? "");
      setSelectedAgentId(null);
      setActiveStatementIndex(0);
      setActiveLayer("report");
      setNotice("已载入独立议会回顾");
    } catch (err) {
      setError(userMessageForError(err, "载入议会回顾失败"));
    } finally {
      busyRef.current = false;
      setBusy(false);
      setBusyLabel(null);
    }
  }

  async function createAndFrame() {
    if (!hasModelConnection) {
      setError(userMessageForError("MODEL_CONNECTION_REQUIRED", "请先配置模型连接"));
      setActiveLayer("setup");
      return;
    }
    setBusy(true);
    setBusyLabel("正在创建会议并调用模型生成议案...");
    setError(null);
    try {
      const created = await api.createSession({
        original_question: question,
        agent_count: agentCount,
        planned_rounds: rounds,
        budget_cents: budgetCents,
        model_connection_id: modelConnectionId,
        delegate_model_id: delegateModelId || null,
        chair_model_id: chairModelId || null,
        preferences: { decision_style: "balanced", web_research: true, file_evidence: true }
      });
      const framed = await api.frameMotion(created.id);
      setSession(framed);
      setReplay(await api.replay(framed.id));
      setMotionDraft(framed.motion ?? "");
      setActiveLayer("background");
      setNotice("议案已生成，请确认或修改后继续");
    } catch (err) {
      setError(userMessageForError(err, "创建失败"));
    } finally {
      setBusy(false);
      setBusyLabel(null);
    }
  }

  async function refresh(id = session?.id) {
    if (!id) return;
    const nextReplay = await api.replay(id);
    setReplay(nextReplay);
    setSession(nextReplay.session);
  }

  async function createDraftSession(): Promise<Session> {
    const created = await api.createSession({
      original_question: question,
      agent_count: agentCount,
      planned_rounds: rounds,
      budget_cents: budgetCents,
      model_connection_id: modelConnectionId || null,
      delegate_model_id: delegateModelId || null,
      chair_model_id: chairModelId || null,
      preferences: { decision_style: "balanced", web_research: true, file_evidence: true }
    });
    const nextReplay = await api.replay(created.id);
    setSession(nextReplay.session);
    setReplay(nextReplay);
    return nextReplay.session;
  }

  async function ensureBackgroundSession(): Promise<Session> {
    if (session) return session;
    setNotice("已自动创建会议草稿，正在写入背景信息");
    return createDraftSession();
  }

  async function uploadFile(file: File | undefined) {
    if (!file) return;
    setBusy(true);
    setBusyLabel("正在上传并解析文件...");
    setError(null);
    setNotice(null);
    setUploadName(file.name);
    try {
      const current = await ensureBackgroundSession();
      await api.uploadEvidenceFile(current.id, file);
      const nextReplay = await api.replay(current.id);
      setReplay(nextReplay);
      setSession(nextReplay.session);
      setNotice(`文件已上传：${file.name}`);
    } catch (err) {
      setError(userMessageForError(err, "上传失败"));
    } finally {
      setBusy(false);
      setBusyLabel(null);
    }
  }

  async function confirmMotion() {
    if (!session || !motionDraft.trim()) return;
    await runStep(async () => api.confirmMotion(session.id, motionDraft.trim()), undefined, "议案已确认");
  }

  async function addTextBackground() {
    if (!backgroundInfo.trim()) return;
    setBusy(true);
    setBusyLabel("正在写入背景信息...");
    setError(null);
    setNotice(null);
    try {
      const current = await ensureBackgroundSession();
      await api.addEvidence(current.id, backgroundInfo.trim());
      const nextReplay = await api.replay(current.id);
      setReplay(nextReplay);
      setSession(nextReplay.session);
      setNotice("背景信息已加入");
    } catch (err) {
      setError(userMessageForError(err, "加入背景失败"));
    } finally {
      setBusy(false);
      setBusyLabel(null);
    }
  }

  async function addUrlBackground() {
    if (!urlValue.trim() || !urlSummary.trim()) return;
    setBusy(true);
    setBusyLabel("正在写入 URL 背景...");
    setError(null);
    setNotice(null);
    try {
      const current = await ensureBackgroundSession();
      await api.addUrlEvidence(current.id, urlName.trim() || urlValue.trim(), urlValue.trim(), urlSummary.trim());
      const nextReplay = await api.replay(current.id);
      setReplay(nextReplay);
      setSession(nextReplay.session);
      setNotice("URL 背景已加入");
    } catch (err) {
      setError(userMessageForError(err, "加入 URL 背景失败"));
    } finally {
      setBusy(false);
      setBusyLabel(null);
    }
  }

  async function submitIntervention() {
    if (!session) return;
    const payload: Record<string, unknown> = interventionText.trim() ? { note: interventionText.trim() } : {};
    if (interventionType === "extend_round") payload.rounds = 1;
    await runStep(
      async () => api.addIntervention(session.id, interventionType, payload),
      interventionType === "early_vote" ? "report" : "chamber",
      "干预已记录"
    );
  }

  async function completeDefaultFlow() {
    if (!hasModelConnection) {
      setError(userMessageForError("MODEL_CONNECTION_REQUIRED", "请先配置模型连接"));
      setActiveLayer("setup");
      return;
    }
    setBusy(true);
    setBusyLabel("正在跑通默认会议，这会连续调用真实模型...");
    setError(null);
    setNotice("正在自动跑通默认流程");
    try {
      const created = await api.createSession({
        original_question: question,
        agent_count: agentCount,
        planned_rounds: rounds,
        budget_cents: budgetCents,
        model_connection_id: modelConnectionId,
        delegate_model_id: delegateModelId || null,
        chair_model_id: chairModelId || null,
        preferences: { decision_style: "balanced", web_research: true, file_evidence: true }
      });
      const framed = await api.frameMotion(created.id);
      await api.confirmMotion(framed.id, framed.motion ?? question);
      if (backgroundInfo.trim()) await api.addEvidence(framed.id, backgroundInfo.trim());
      await api.generateRoster(framed.id);
      for (let index = 0; index < rounds; index += 1) {
        await api.startRound(framed.id);
      }
      await api.vote(framed.id);
      const nextReplay = await api.replay(framed.id);
      setSession(nextReplay.session);
      setReplay(nextReplay);
      setMotionDraft(nextReplay.session.motion ?? "");
      setActiveLayer("report");
      setNotice("默认流程已完整跑通");
    } catch (err) {
      setError(userMessageForError(err, "自动跑通失败"));
    } finally {
      setBusy(false);
      setBusyLabel(null);
    }
  }

  return (
    <main ref={rootRef} className="game-shell min-h-screen overflow-hidden">
      <header className="game-topbar">
        <div className="flex items-center gap-3">
          <div className="game-logo"><Crown size={22} /></div>
          <div>
            <h1 className="text-2xl font-black text-[#462a18]">AI议会亭</h1>
            <p className="text-sm font-semibold text-[#7d5437]">像素议会回合制审议</p>
          </div>
        </div>
        <div className="flex flex-wrap items-center justify-end gap-2">
          <StatusPill label={userStatus.label} />
          <StatusPill label={`第 ${session?.current_round ?? 0}/${session?.planned_rounds ?? rounds} 轮`} />
          <StatusPill label={`预算 ${session?.spent_cents ?? 0}/${session?.budget_cents ?? budgetCents} 分`} />
          <Link className="game-button secondary" href="/model-connections">
            <KeyRound size={16} />
            模型连接
          </Link>
          <button className="game-button secondary" onClick={() => refresh()} disabled={!session || busy}>
            <RefreshCcw size={16} />
            刷新
          </button>
        </div>
      </header>

      <section className="mx-auto max-w-[1500px] px-4 py-4">
        <nav className="layer-nav" aria-label="工作台分层导航">
          {layers.map((layer, index) => (
            <button
              key={layer.key}
              className={`layer-tab ${activeLayer === layer.key ? "active" : ""}`}
              onClick={() => setActiveLayer(layer.key)}
            >
              <span className="layer-step">{index + 1}</span>
              <span className="layer-icon">{layer.icon}</span>
              <span>
                <strong>{layer.title}</strong>
                <small>{layer.desc}</small>
              </span>
            </button>
          ))}
        </nav>

        <div className="session-guide" role="status" aria-live="polite">
          <div>
            <strong>{userStatus.title}</strong>
            <span>{userStatus.description}</span>
          </div>
          <div>
            <strong>{progress.label}</strong>
            <span>{progress.detail}</span>
          </div>
          <div>
            <strong>下一步</strong>
            <span>{nextAction}</span>
          </div>
        </div>

        {costStages.length ? (
          <div className="cost-stage-strip" aria-label="阶段实际成本">
            {costStages.map((stage) => (
              <div key={stage.purpose} className="cost-stage-item">
                <strong>{stage.label}</strong>
                <span>{stage.spent_cents} 分</span>
                <small>{stage.call_count} 次调用 / {stage.total_tokens} tokens</small>
              </div>
            ))}
          </div>
        ) : null}

        {notice ? (
          <div className="layer-notice">
            <CheckCircle2 size={18} />
            {notice}
          </div>
        ) : null}
        {busy && busyLabel ? (
          <div className="layer-loading" role="status" aria-live="polite">
            <span className="pixel-spinner" aria-hidden="true" />
            {busyLabel}
          </div>
        ) : null}
        {error ? (
          <div className="layer-error" role="alert">
            <strong>需要处理：</strong>
            <span>{error}</span>
          </div>
        ) : null}

        <section className="layer-stage">
          {activeLayer === "setup" ? (
            <div className="space-y-4">
              <div className="layer-grid two">
                <GamePanel title="开局设置" icon={<Gavel size={18} />}>
                  <label className="game-label">本局议题</label>
                  <textarea className="game-input min-h-36" value={question} onChange={(event) => setQuestion(event.target.value)} />
                  <div className="mt-3 grid grid-cols-3 gap-3">
                    <NumberField label="参与者" value={agentCount} min={4} max={21} step={1} onChange={setAgentCount} />
                    <NumberField label="轮次" value={rounds} min={1} max={9} step={1} onChange={setRounds} />
                    <NumberField label="预算(分)" value={budgetCents} min={1} max={50000} step={10} onChange={setBudgetCents} />
                  </div>
                  <div className="estimate-strip mt-3">
                    <span>预计模型调用：约 {estimatedCalls} 次</span>
                    <span>预计成本区间：{formatTokens(estimatedTokens.low)}-{formatTokens(estimatedTokens.high)} tokens</span>
                    <span>硬预算：{budgetCents} 分，{budgetRiskLabel}</span>
                  </div>
                  <button className="game-button primary mt-4 w-full justify-center" disabled={busy} onClick={createAndFrame}>
                    <Play size={17} />
                    {busyLabel?.includes("生成议案") ? "生成议案中..." : "创建议案"}
                  </button>
                  <button className="game-button secondary mt-3 w-full justify-center" disabled={busy} onClick={completeDefaultFlow}>
                    <Sparkles size={17} />
                    {busyLabel?.includes("默认会议") ? "默认会议运行中..." : "一键跑通默认会议"}
                  </button>
                </GamePanel>

                <GamePanel title="模型阵容" icon={<KeyRound size={18} />}>
                  <div className="game-nested">
                    <div className="mb-2 flex items-center justify-between">
                      <span className="text-sm font-black text-[#462a18]">真实 API 连接</span>
                      <Link className="text-xs font-bold text-[#8d3d2f] underline" href="/model-connections">配置 Key</Link>
                    </div>
                    {connections.length ? (
                      <>
                        <select className="game-select" value={modelConnectionId} onChange={(event) => {
                          const nextId = event.target.value;
                          const next = connections.find((item) => item.id === nextId);
                          const defaultModel = next?.default_model_id ?? next?.models[0]?.provider_model_id ?? "";
                          setModelConnectionId(nextId);
                          setDelegateModelId(defaultModel);
                          setChairModelId(defaultModel);
                        }}>
                          {connections.map((item) => (
                            <option key={item.id} value={item.id}>{item.display_name} · ****{item.key_last_four}</option>
                          ))}
                        </select>
                        {selectedConnection ? (
                          <div className="mt-3 grid gap-3">
                            <ModelSelect label="议员模型" value={delegateModelId} models={selectedConnection.models} onChange={setDelegateModelId} />
                            <ModelSelect label="议长模型" value={chairModelId} models={selectedConnection.models} onChange={setChairModelId} />
                          </div>
                        ) : null}
                      </>
                    ) : (
                      <div className="pixel-help">
                        尚未配置任何 API。请进入“模型连接”页面添加 OpenAI-compatible、DeepSeek、通义、Moonshot、智谱或 Anthropic Key。
                      </div>
                    )}
                  </div>
                  <div className="pixel-help mt-4">
                    每局议会独立创建和回放；未完成报告的会话不会进入回顾列表，7 天后自动清理。
                  </div>
                </GamePanel>
              </div>

              <GamePanel title="议会回顾" icon={<ScrollText size={18} />}>
                <div className="review-grid">
                  {sessionReviews.length ? sessionReviews.map((item) => (
                    <button
                      key={item.id}
                      className="review-card"
                      disabled={busy}
                      onClick={() => openReview(item.id)}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <strong>{item.motion ?? item.original_question}</strong>
                        <span>{item.agent_count}人/{item.planned_rounds}轮</span>
                      </div>
                      <p>{item.first_paragraph.replace(/\*\*/g, "")}</p>
                      <small>{new Date(item.report_created_at).toLocaleString("zh-CN")}</small>
                    </button>
                  )) : (
                    <div className="pixel-help">暂无已完成结算报告的议会。未完成的草稿和进行中会议会自动隔离，不会显示在这里。</div>
                  )}
                </div>
              </GamePanel>
            </div>
          ) : null}

          {activeLayer === "background" ? (
            <div className="layer-grid two">
              <GamePanel title="议案确认" icon={<Gavel size={18} />}>
                <div className="pixel-help mb-3">
                  后续角色、发言和投票都会围绕确认后的议案执行。背景资料可先上传；系统会自动创建会议草稿。
                </div>
                <textarea
                  className="game-input min-h-36"
                  value={motionDraft}
                  onChange={(event) => setMotionDraft(event.target.value)}
                  placeholder="创建议案后，这里会出现标准议案..."
                />
                <button className="game-button primary mt-3 w-full" disabled={!session || busy || !motionDraft.trim()} onClick={confirmMotion}>
                  <CheckCircle2 size={15} />
                  确认议案
                </button>
                <div className="step-hint mt-3">{session?.status === "MOTION_CONFIRMED" || session?.status === "EVIDENCE_READY" ? "议案已确认，可以继续收录背景或生成角色。" : "确认前可直接编辑议案文本。"}</div>
              </GamePanel>

              <GamePanel title="背景信息" icon={<BookOpen size={18} />}>
                <textarea
                  className="game-input min-h-56"
                  value={backgroundInfo}
                  onChange={(event) => setBackgroundInfo(event.target.value)}
                  placeholder="填写本局背景、约束、上下文、已知资料..."
                />
                <div className="mt-3 grid grid-cols-2 gap-2">
                  <button
                    className="game-button secondary justify-center"
                    disabled={busy || !backgroundInfo.trim()}
                    onClick={addTextBackground}
                  >
                    <Sparkles size={15} />
                    加入背景
                  </button>
                  <label className={`game-button upload justify-center ${busy ? "opacity-50" : "cursor-pointer"}`}>
                    <FileUp size={15} />
                    上传文件
                    <input
                      className="hidden"
                      type="file"
                      accept=".txt,.md,.pdf,.docx"
                      disabled={busy}
                      onChange={(event) => uploadFile(event.target.files?.[0])}
                    />
                  </label>
                </div>
                {uploadName ? <div className="mt-3 text-xs font-black text-[#16755c]">最近上传：{uploadName}</div> : null}
              </GamePanel>

              <GamePanel title="URL / 联网摘要" icon={<FileUp size={18} />}>
                <label className="game-label">来源名称</label>
                <input className="game-input mt-1" value={urlName} onChange={(event) => setUrlName(event.target.value)} />
                <label className="game-label mt-3">来源链接</label>
                <input
                  className="game-input mt-1"
                  value={urlValue}
                  onChange={(event) => setUrlValue(event.target.value)}
                  placeholder="https://example.com/source"
                />
                <label className="game-label mt-3">检索摘要 / 关键内容</label>
                <textarea
                  className="game-input mt-1 min-h-28"
                  value={urlSummary}
                  onChange={(event) => setUrlSummary(event.target.value)}
                  placeholder="粘贴联网检索得到的摘要、关键事实、引用位置..."
                />
                <button className="game-button secondary mt-3 w-full" disabled={busy || !urlValue.trim() || !urlSummary.trim()} onClick={addUrlBackground}>
                  <BookOpen size={15} />
                  加入 URL 背景
                </button>
              </GamePanel>

              <GamePanel title="已收录背景" icon={<ShieldCheck size={18} />}>
                <div className="evidence-list">
                  {evidenceItems.length ? evidenceItems.map((item) => (
                    <div key={item.id} className="game-scroll-card">
                      <div className="flex items-center justify-between gap-2">
                        <span className="truncate font-black">{item.evidence_code}</span>
                        <span className={item.injection_risk ? "text-[#b13b2f]" : "text-[#16755c]"}>
                          {item.injection_risk ? "需警惕" : "已收录"}
                        </span>
                      </div>
                      <div className="mt-1 flex flex-wrap gap-2 text-[10px] uppercase tracking-[0.08em] text-[#6c6256]">
                        <span>{item.source_name}</span>
                        <span>行 {String(item.locator?.start_line ?? "-")}-{String(item.locator?.end_line ?? "-")}</span>
                        <span>HASH {item.content_hash.slice(0, 12)}</span>
                      </div>
                      <p className="mt-1 text-xs leading-5">{item.content_summary}</p>
                    </div>
                  )) : (
                    <div className="pixel-help">这里会显示手动背景和上传文件解析后的资料。</div>
                  )}
                </div>
                <button
                  className="game-button primary mt-4 w-full"
                  disabled={!session || busy}
                  onClick={() => runStep(async () => session && api.generateRoster(session.id), "chamber", "角色已生成", "正在生成角色卡...")}
                >
                  <ShieldCheck size={15} />
                  {busyLabel?.includes("角色") ? "生成角色中..." : "生成角色并进入议场"}
                </button>
              </GamePanel>
            </div>
          ) : null}

          {activeLayer === "chamber" ? (
            <div className="layer-grid chamber">
              <GamePanel title="局内操作" icon={<Swords size={18} />}>
                <div className="step-hint mb-3">
                  {latestRound?.objective ? `本轮目标：${latestRound.objective}` : "生成角色后，系统会按轮次目标组织盲审、交叉质询和复议。"}
                </div>
                <div className="action-row">
                  <button className="game-button primary" disabled={!session || busy} onClick={() => runStep(async () => session && api.generateRoster(session.id), undefined, "角色已生成", "正在生成角色卡...")}>
                    <ShieldCheck size={15} />
                    {busyLabel?.includes("角色") ? "生成中..." : "生成角色"}
                  </button>
                  <button
                    className="game-button primary"
                    disabled={!canStartRound}
                    onClick={startRoundFromChamber}
                  >
                    <Play size={15} />
                    {busyLabel?.includes("发言")
                      ? "模型发言中..."
                      : session?.status === "ROUND_RUNNING"
                        ? "模型发言中..."
                      : session && session.current_round >= session.planned_rounds
                        ? "轮次已完成"
                        : "开始轮次"}
                  </button>
                  <button className="game-button secondary" disabled={!session || busy} onClick={() => runStep(async () => session && setSession(await api.pause(session.id)), undefined, "会议已暂停", "正在暂停会议...")}>
                    <Pause size={15} />
                    暂停
                  </button>
                  <button className="game-button secondary" disabled={!session || busy} onClick={() => runStep(async () => session && setSession(await api.resume(session.id)), undefined, "会议已恢复", "正在恢复会议...")}>
                    <Play size={15} />
                    恢复
                  </button>
                  <button className="game-button danger" disabled={!session || busy} onClick={() => runStep(async () => session && api.closeDebate(session.id), "report", "已进入投票准备", "正在提前结束辩论...")}>
                    <Vote size={15} />
                    提前投票
                  </button>
                  <button className="game-button danger" disabled={!session || busy} onClick={() => runStep(async () => session && api.vote(session.id), "report", "投票和报告已完成", "正在密封投票并生成报告...")}>
                    <Vote size={15} />
                    {busyLabel?.includes("投票") ? "投票中..." : "密封投票"}
                  </button>
                </div>
              </GamePanel>

              <GamePanel title="轮间干预" icon={<BookOpen size={18} />}>
                <div className="intervention-grid">
                  <select className="game-select" value={interventionType} onChange={(event) => setInterventionType(event.target.value)}>
                    <option value="continue">继续下一轮</option>
                    <option value="add_question">追加问题</option>
                    <option value="target_agent">指定代理回答</option>
                    <option value="request_evidence">要求补证</option>
                    <option value="fix_fact">固定事实</option>
                    <option value="exclude_evidence">排除证据</option>
                    <option value="extend_round">增加一轮</option>
                    <option value="early_vote">提前投票</option>
                  </select>
                  <textarea
                    className="game-input min-h-24"
                    value={interventionText}
                    onChange={(event) => setInterventionText(event.target.value)}
                    placeholder="写入本轮之后的用户干预，例如：请风险审查员重点回答合规成本。"
                  />
                  <button className="game-button secondary" disabled={!session || busy} onClick={submitIntervention}>
                    <Sparkles size={15} />
                    {busyLabel?.includes("干预") ? "记录中..." : "记录干预"}
                  </button>
                </div>
              </GamePanel>

              <section className="game-table-panel layer-card">
                <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
                  <div>
                    <div className="text-sm font-black text-[#7d5437]">像素圆桌审议场</div>
                    <div className="text-xs font-bold text-[#9b7658]">点击像素头像查看角色卡；当前发言会弹出对话框</div>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    <StatusPill label={`第 ${session?.current_round ?? 0}/${session?.planned_rounds ?? rounds} 轮`} />
                    <StatusPill label={`${activeAgents.length || agentCount} 正式席${reserveAgents.length ? ` · ${reserveAgents.length} 候补` : ""}`} />
                    {latestStatements.length ? <StatusPill label={`发言 ${activeStatementIndex + 1}/${latestStatements.length}`} /> : null}
                  </div>
                </div>

                <div className="council-stage">
                  <div className="moon-board">
                    <div className="chair-dais">
                      <Crown size={34} />
                      <span>{activeAgent?.name ?? "等待发言"}</span>
                    </div>
                    {tableAgents.length ? (
                      tableAgents.map((agent) => (
                        <button
                          key={agent.id}
                          className={`seat-token ${agent.id === activeAgentId ? "speaking" : ""} ${agent.camp}`}
                          style={agent.seatStyle}
                          onClick={() => {
                            setSelectedAgentId(agent.id);
                            setActiveLayer("roles");
                          }}
                          title={`${agent.alias} · ${agent.name}`}
                        >
                          <span className="avatar-sprite" style={agent.avatarStyle} aria-label={`${agent.alias} avatar`} />
                          <span className="seat-name">{agent.alias}</span>
                          <span className="seat-role">{agent.name}</span>
                          {agent.id === activeAgentId && (activeStatement || roundRunning) ? (
                            <span className="speech-bubble">
                              {activeStatement ? cleanStatement(activeStatement.public_statement) : `${agent.name} 正在组织本轮观点，稍后会写入文字记录。`}
                            </span>
                          ) : null}
                        </button>
                      ))
                    ) : (
                      <div className="empty-stage">
                        <Sparkles size={44} />
                        <p>先在背景层生成角色，再开始轮次。</p>
                      </div>
                    )}
                  </div>
                </div>
                <div className="speech-controls">
                  <button
                    className={`mini-pixel-button ${autoPlayStatements ? "active" : ""}`}
                    disabled={!latestStatements.length || busy}
                    onClick={() => setAutoPlayStatements((value) => !value)}
                  >
                    {autoPlayStatements ? "自动播放中" : "自动播放"}
                  </button>
                  <button
                    className="mini-pixel-button"
                    disabled={!latestStatements.length || busy}
                    onClick={() => {
                      setAutoPlayStatements(false);
                      setActiveStatementIndex((index) => (index + 1) % latestStatements.length);
                    }}
                  >
                    插话 / 下一位
                  </button>
                </div>
                <div className="speech-transcript" aria-label="文字版发言记录">
                  <div className="transcript-title">文字记录</div>
                  {latestStatements.length ? latestStatements.map((statement, index) => {
                    const agentIndex = agents.findIndex((item) => item.id === statement.agent_id);
                    const agent = agents[agentIndex];
                    const alias = agent?.camp === "chair" ? "议长" : agent?.name ?? "未知角色";
                    return (
                      <button
                        key={`${statement.agent_id}-line-${index}`}
                        className={`transcript-line ${index === activeStatementIndex ? "active" : ""}`}
                        onClick={() => {
                          setAutoPlayStatements(false);
                          setActiveStatementIndex(index);
                          setSelectedAgentId(statement.agent_id);
                        }}
                      >
                        <strong>{alias}：</strong>
                        <span>{formatStatement(cleanStatement(statement.public_statement))}</span>
                      </button>
                    );
                  }) : (
                    <div className="transcript-empty">开始轮次后，会按“林律：……”的形式显示每位模型的发言。</div>
                  )}
                </div>
              </section>
            </div>
          ) : null}

          {activeLayer === "roles" ? (
            <div className="layer-grid two">
              <GamePanel title="角色卡" icon={<ScrollText size={18} />}>
                {selectedAgent ? (
                  <div className="role-card">
                    <span
                      className="avatar-sprite large"
                      style={avatarStyleFromAgent(selectedAgent, agents.findIndex((item) => item.id === selectedAgent.id))}
                      aria-label={`${selectedAgent.name} avatar`}
                    />
                    <div>
                      <div className="text-xl font-black text-[#462a18]">{selectedAgent.name}</div>
                      <div className="text-sm font-bold text-[#8d6042]">
                        {String(selectedAgent.persona?.title ?? "独立代理")} · {selectedAgent.status === "reserve" ? "候补席" : "正式席"}
                      </div>
                      <div className="mt-2 grid grid-cols-2 gap-2 text-xs font-bold">
                        <Badge label="阵营职责" value={campLabel(selectedAgent.camp)} />
                        <Badge label="当前立场" value={selectedAgent.current_stance} />
                        <Badge label="职业领域" value={selectedAgent.domain} />
                        <Badge label="置信度" value={`${selectedAgent.confidence}%`} />
                        <Badge label="利益主体" value={personaText(selectedAgent, "stakeholder")} />
                        <Badge label="风险偏好" value={personaText(selectedAgent, "risk_preference")} />
                        <Badge label="证据范围" value={personaText(selectedAgent, "evidence_scope")} />
                        <Badge label="时间尺度" value={personaText(selectedAgent, "time_horizon")} />
                      </div>
                      <p className="mt-3 rounded-xl bg-[#fff4cf] p-3 text-sm font-semibold leading-6 text-[#634126]">{selectedAgent.objective}</p>
                      <div className="mt-3 rounded-xl bg-[#f1ffe7] p-3 text-sm font-semibold leading-6 text-[#31512f]">
                        <div className="mb-1 font-black text-[#254225]">差异原因</div>
                        <p>{personaText(selectedAgent, "distinct_reason")}</p>
                        <div className="mt-2 grid gap-2 text-xs leading-5">
                          <p><strong>决策指标：</strong>{personaText(selectedAgent, "decision_metric")}</p>
                          <p><strong>默认怀疑点：</strong>{personaText(selectedAgent, "default_suspicion")}</p>
                          <p><strong>反转条件：</strong>{personaText(selectedAgent, "reversal_condition")}</p>
                          <p><strong>辩论职责：</strong>{personaText(selectedAgent, "debate_duty")}</p>
                        </div>
                      </div>
                      {selectedAgentOpening?.main_claim ? (
                        <div className="mt-3 rounded-xl bg-[#fff7c7] p-3 text-sm font-semibold leading-6 text-[#634126]">
                          <div className="mb-1 font-black text-[#462a18]">初始观点</div>
                          <p>{selectedAgentOpening.main_claim}</p>
                          {selectedAgentOpening.arguments?.length ? (
                            <ul className="mt-2 list-disc pl-5 text-xs leading-5">
                              {selectedAgentOpening.arguments.slice(0, 3).map((argument, index) => (
                                <li key={`${selectedAgent.id}-opening-${index}`}>{argument.claim ?? argument.basis}</li>
                              ))}
                            </ul>
                          ) : null}
                        </div>
                      ) : null}
                      <p className="mt-3 rounded-xl bg-[#e5f7ff] p-3 text-sm font-semibold leading-6 text-[#274765]">专属 Skill：{selectedAgent.skill_prompt || "按角色职责进行独立审查。"}</p>
                      <p className="mt-3 rounded-xl bg-[#fffaf0] p-3 text-xs font-semibold leading-5 text-[#634126]">
                        偏差约束：{selectedAgent.bias_to_avoid?.join("；") || "避免机械复述和忽略反方观点。"}
                      </p>
                    </div>
                  </div>
                ) : (
                  <div className="space-y-3">
                    <div className="pixel-help">从议场点击任意像素头像，查看此模型的背景信息、职业、姓名、阵营职责和当前立场。</div>
                    {rosterReview ? (
                      <div className="rounded-xl bg-[#f1ffe7] p-3 text-sm font-semibold leading-6 text-[#31512f]">
                        <div className="font-black text-[#254225]">角色差异审查</div>
                        <p>
                          覆盖 {String(rosterReview.unique_domain_count ?? 0)} 个专业或利益维度，
                          {String(rosterReview.unique_objective_count ?? 0)} 个不同核心目标。
                        </p>
                        {Array.isArray(rosterReview.repair_events) && rosterReview.repair_events.length ? (
                          <ul className="mt-2 list-disc pl-5 text-xs leading-5">
                            {rosterReview.repair_events.map((event, index) => (
                              <li key={`repair-${index}`}>{String((event as Record<string, unknown>).reason ?? "已修复重复角色")}</li>
                            ))}
                          </ul>
                        ) : (
                          <p className="mt-1 text-xs">未发现需要重生成的重复角色。</p>
                        )}
                      </div>
                    ) : null}
                    {activeAgents.length ? (
                      <div className="review-grid">
                        {activeAgents.map((agent, index) => (
                          <button
                            key={agent.id}
                            className="review-card"
                            onClick={() => setSelectedAgentId(agent.id)}
                          >
                            <strong>{index + 1}. {agent.name}</strong>
                            <span>{String(agent.persona?.title ?? "独立代理")} · {campLabel(agent.camp)}</span>
                            <small>{personaText(agent, "stakeholder")} / {personaText(agent, "evidence_scope")}</small>
                            <p>{agent.objective}</p>
                            <p>{personaText(agent, "distinct_reason")}</p>
                          </button>
                        ))}
                      </div>
                    ) : null}
                    {reserveAgents.length ? (
                      <div className="reserve-grid">
                        {reserveAgents.map((agent, index) => (
                          <button key={agent.id} className="reserve-token" onClick={() => setSelectedAgentId(agent.id)}>
                            <span className="avatar-sprite mini" style={avatarStyleFromAgent(agent, activeAgents.length + index)} />
                            <strong>{agent.name}</strong>
                            <small>{String(agent.persona?.title ?? agent.domain)}</small>
                          </button>
                        ))}
                      </div>
                    ) : null}
                  </div>
                )}
              </GamePanel>

              <GamePanel title="发言记录" icon={<BookOpen size={18} />}>
                <div className="dialog-list">
                  {latestStatements.length ? latestStatements.map((statement, index) => {
                    const agent = agents.find((item) => item.id === statement.agent_id);
                    return (
                      <button
                        key={`${statement.agent_id}-${index}`}
                        className={`dialog-log ${index === activeStatementIndex ? "active" : ""}`}
                        onClick={() => {
                          setActiveStatementIndex(index);
                          setSelectedAgentId(statement.agent_id);
                          setActiveLayer("chamber");
                        }}
                      >
                        <span>{agent?.name ?? "未知角色"}</span>
                        <p>{formatStatement(cleanStatement(statement.public_statement))}</p>
                      </button>
                    );
                  }) : (
                    <div className="pixel-help">开始轮次后，这里会出现每个模型的发言记录。</div>
                  )}
                </div>
              </GamePanel>
            </div>
          ) : null}

          {activeLayer === "report" ? (
            <div className="layer-grid two">
              <GamePanel title="密封投票" icon={<Vote size={18} />}>
                <div className="pixel-help">
                  {reportGenerated
                    ? "投票已完成，选票已揭示并写入右侧结算报告。"
                    : "投票完成前不展示票向；投票完成后进入结算报告。失败代理会先重试，再按后端规则处理替补。"}
                </div>
                <div className="sealed-progress mt-3">
                  <ShieldCheck size={16} />
                  <span>{voteProgressLabel}</span>
                </div>
                {votesRevealed ? (
                  <div className="pixel-help mt-4">本局密封投票已完成，不能重复启动。</div>
                ) : (
                  <button
                    className="game-button danger mt-4 w-full"
                    disabled={!canStartVote || busy}
                    onClick={() => runStep(async () => session && api.vote(session.id), undefined, "投票和报告已完成", "正在密封投票并生成报告...")}
                  >
                    <Vote size={15} />
                    {busyLabel?.includes("投票") ? "投票中..." : "启动密封投票"}
                  </button>
                )}
                <div className="vote-list mt-4">
                  {revealedVoteRecords.length ? revealedVoteRecords.map((vote) => {
                    const agent = agents.find((item) => item.id === vote.agent_id);
                    return (
                      <div className="vote-row" key={vote.agent_id}>
                        <strong>{agent?.name ?? vote.agent_id}</strong>
                        <span>{vote.vote === "support" ? "支持" : "反对"} · {vote.confidence}%</span>
                        <p>{vote.top_reasons?.join("；")}</p>
                      </div>
                    );
                  }) : (
                    <div className="pixel-help mt-3">投票完成前，前端只显示密封收票状态，不渲染任何代理票向。</div>
                  )}
                </div>
              </GamePanel>

              <GamePanel title="结算报告" icon={<ScrollText size={18} />}>
                {replay?.report ? (
                  <div className="space-y-3">
                    <div className="action-row">
                      <a className="game-button secondary" href={session ? api.reportMarkdownUrl(session.id) : "#"} download>
                        <Download size={15} />
                        下载 Markdown
                      </a>
                      <a className="game-button secondary" href={session ? api.reportPdfUrl(session.id) : "#"} download>
                        <Download size={15} />
                        下载 PDF
                      </a>
                    </div>
                    <div className="rounded-xl bg-[#fff4cf] p-3 text-sm font-black leading-6 text-[#462a18]">
                      {replay.report.first_paragraph.replace(/\*\*/g, "")}
                    </div>
                    <ReportMarkdown markdown={replay.report.markdown} />
                  </div>
                ) : (
                  <div className="pixel-help">密封投票后生成结算报告。</div>
                )}
              </GamePanel>
            </div>
          ) : null}
        </section>
      </section>
    </main>
  );
}

function avatarStyleFromAgent(agent: { avatar_key?: string | null }, fallbackIndex: number): CSSProperties {
  const keyIndex = Number(String(agent.avatar_key ?? "").match(/\d+/)?.[0] ?? fallbackIndex + 1) - 1;
  if (keyIndex >= 12) {
    return newAvatarStyle(keyIndex - 12);
  }
  return avatarStyle(keyIndex);
}

function avatarStyle(index: number): CSSProperties {
  const safeIndex = Math.max(0, index);
  const column = safeIndex % 4;
  const row = Math.floor(safeIndex / 4) % 3;
  return {
    backgroundImage: "url('/avatars/council-sprite.png')",
    backgroundPosition: `${column * 33.333}% ${row * 50}%`
  };
}

function newAvatarStyle(index: number): CSSProperties {
  const safeIndex = Math.max(0, index);
  const column = safeIndex % 6;
  const row = Math.floor(safeIndex / 6) % 4;
  return {
    backgroundImage: "url('/avatars/council-sprite-extra-drawn.png')",
    backgroundPosition: `${column * 20}% ${row * 33.333}%`
  };
}

function seatStyle(index: number, count: number): CSSProperties {
  const total = Math.max(count, 1);
  const angle = (index / total) * Math.PI * 2 - Math.PI / 2;
  const x = 50 + Math.cos(angle) * 39;
  const y = 50 + Math.sin(angle) * 38;
  return { left: `${x}%`, top: `${y}%` };
}

function campLabel(camp: string) {
  if (camp === "support") return "正方";
  if (camp === "opposition") return "反方";
  return "独立议长";
}

function estimatedCallCount(agentCount: number, rounds: number) {
  const votingAgents = Math.max(4, agentCount);
  return 1 + votingAgents + votingAgents * Math.max(1, rounds) * 2 + votingAgents + 1;
}

function estimatedCostRangeCents(agentCount: number, rounds: number) {
  const calls = estimatedCallCount(agentCount, rounds);
  return {
    low: calls,
    high: calls * 3,
  };
}

function estimatedTokenRange(agentCount: number, rounds: number) {
  const calls = estimatedCallCount(agentCount, rounds);
  return {
    low: calls * 1200,
    high: calls * 3600,
  };
}

function formatTokens(value: number) {
  return value.toLocaleString("zh-CN");
}

function sessionStatusView(session: Session | null) {
  const status = session?.status ?? "EMPTY";
  const views: Record<string, { label: string; title: string; description: string }> = {
    EMPTY: { label: "等待开局", title: "还没有会议", description: "先选择模型连接，输入议题并创建议案。" },
    CREATED: { label: "草稿", title: "会议草稿已建立", description: "可以生成标准议案或先补充背景资料。" },
    MOTION_FRAMED: { label: "待确认议案", title: "议案已生成", description: "请检查议案文本，必要时修改后确认。" },
    MOTION_CONFIRMED: { label: "议案已确认", title: "可以收录资料", description: "上传文件、粘贴背景或加入 URL 摘要后生成角色。" },
    EVIDENCE_READY: { label: "资料已收录", title: "背景资料已准备", description: "下一步生成差异化角色卡并进入议场。" },
    ROSTER_CREATED: { label: "角色已生成", title: "代理阵容已就绪", description: "查看角色差异后，可以开始第一轮审议。" },
    ROUND_RUNNING: { label: "模型发言中", title: "正在进行本轮审议", description: "请等待模型依次发言；页面会自动刷新最新进度。" },
    ROUND_REVIEW: { label: "轮次复盘", title: "本轮已完成", description: "可以查看文字记录、追加干预、继续下一轮或进入投票。" },
    USER_DECISION: { label: "等待决策", title: "需要用户决定", description: "请选择继续、补证、暂停或启动密封投票。" },
    VOTING: { label: "密封投票", title: "正在收集选票", description: "投票期间不展示票向，只显示完成进度。" },
    REPORTING: { label: "生成报告", title: "正在生成结算报告", description: "系统正在校验引用、统计票数并写入报告。" },
    COMPLETED: { label: "已完成", title: "会议已结算", description: "可以阅读报告、回放流程并导出 Markdown 或 PDF。" },
    PAUSED: { label: "已暂停", title: "会议暂停中", description: "旧任务不会继续写入；恢复后从当前阶段继续。" },
    FAILED_RETRYABLE: { label: "可重试失败", title: "当前阶段失败", description: "已保留错误位置，可以调整资料、预算或模型连接后重试。" },
    FAILED_FINAL: { label: "最终失败", title: "会议无法继续", description: "请查看错误原因，复制会话信息给维护人员排查。" },
  };
  return views[status] ?? { label: status, title: "未知状态", description: "请刷新会议，确认后端返回的最新状态。" };
}

function sessionProgress(session: Session | null, reportGenerated: boolean) {
  if (!session) return { label: "进度 0/6", detail: "尚未创建会议" };
  const steps = [
    session.motion ? 1 : 0,
    ["MOTION_CONFIRMED", "EVIDENCE_READY", "ROSTER_CREATED", "ROUND_RUNNING", "ROUND_REVIEW", "USER_DECISION", "VOTING", "REPORTING", "COMPLETED"].includes(session.status) ? 1 : 0,
    ["EVIDENCE_READY", "ROSTER_CREATED", "ROUND_RUNNING", "ROUND_REVIEW", "USER_DECISION", "VOTING", "REPORTING", "COMPLETED"].includes(session.status) ? 1 : 0,
    ["ROSTER_CREATED", "ROUND_RUNNING", "ROUND_REVIEW", "USER_DECISION", "VOTING", "REPORTING", "COMPLETED"].includes(session.status) ? 1 : 0,
    session.current_round > 0 ? 1 : 0,
    reportGenerated || session.status === "COMPLETED" ? 1 : 0,
  ].reduce((sum, item) => sum + item, 0);
  return {
    label: `进度 ${steps}/6`,
    detail: `议案、确认、资料、角色、轮次、报告；当前第 ${session.current_round}/${session.planned_rounds} 轮`,
  };
}

function nextActionView(
  session: Session | null,
  state: { hasModelConnection: boolean; hasEvidence: boolean; hasMotionDraft: boolean; reportGenerated: boolean; busy: boolean }
) {
  if (state.busy) return "等待当前操作完成，按钮已临时锁定，避免重复提交。";
  if (!state.hasModelConnection) return "先进入模型连接页添加 API Key，然后回到开局页。";
  if (!session) return "输入议题，选择参与者、轮次和预算，然后创建议案。";
  if (session.status === "MOTION_FRAMED") return state.hasMotionDraft ? "确认或修改议案文本。" : "等待议案文本生成完成。";
  if (session.status === "MOTION_CONFIRMED") return state.hasEvidence ? "生成角色并进入议场。" : "加入背景资料或直接生成角色。";
  if (session.status === "EVIDENCE_READY") return "生成角色卡，查看每个代理的差异原因。";
  if (session.status === "ROSTER_CREATED") return "开始下一轮审议。";
  if (session.status === "ROUND_REVIEW") return session.current_round >= session.planned_rounds ? "进入密封投票。" : "查看本轮记录，继续下一轮或提前投票。";
  if (session.status === "USER_DECISION") return "记录干预、恢复流程或启动密封投票。";
  if (session.status === "PAUSED") return "确认资料和预算后点击恢复。";
  if (session.status === "FAILED_RETRYABLE") return "按错误提示调整后重试当前阶段。";
  if (state.reportGenerated || session.status === "COMPLETED") return "查看回放和报告，按需下载 Markdown 或 PDF。";
  return "等待当前阶段更新。";
}

function userMessageForError(err: unknown, fallback: string) {
  const raw = typeof err === "string" ? err : err instanceof Error ? err.message : fallback;
  if (raw.includes("MODEL_AUTH_FAILED") || raw.includes("API Key 无效") || raw.includes("权限不足或供应商拒绝访问")) {
    return "模型认证失败：API Key 无效、额度不足或供应商拒绝访问。请在“模型连接”页面重新测试或替换 Key。";
  }
  if (raw.includes("MODEL_TIMEOUT") || raw.includes("响应超时") || raw.includes("504")) {
    return "模型响应超时：本阶段未完成。请稍后重试，或切换到响应更稳定的模型连接。";
  }
  if (raw.includes("MODEL_CONNECTION_REQUIRED") || raw.includes("MODEL_CONNECTION_UNAVAILABLE") || raw.includes("模型 API Key") || raw.includes("模型连接")) {
    return "模型连接不可用：请在“模型连接”页面配置或重新测试 API Key，再回到本局继续。";
  }
  if (raw.includes("BUDGET_EXHAUSTED") || raw.includes("预算不足")) {
    return "预算不足：本局已暂停。请提高预算，或减少代理数量/轮次后再继续。";
  }
  if (raw.includes("authentication required") || raw.includes("invalid token") || raw.includes("401")) {
    return "权限不足：请重新登录或确认当前账号是否有权访问这场会议。";
  }
  if (raw.includes("another organization") || raw.includes("403")) {
    return "权限不足：当前账号不能访问其他组织的会议、文件或模型连接。";
  }
  if (raw.includes("413") || raw.includes("too large") || raw.includes("超大")) {
    return "文件过大：请压缩文件、拆分资料，或只上传与本局决策相关的片段。";
  }
  if (raw.includes("415") || raw.includes("unsupported") || raw.includes("伪造文件类型") || raw.includes("不支持")) {
    return "文件类型不受支持：请上传 .txt、.md、.pdf 或 .docx，并确认文件内容与扩展名一致。";
  }
  if (raw.includes("file") || raw.includes("upload") || raw.includes("文件") || raw.includes("上传")) {
    return `文件处理失败：${raw}`;
  }
  if (raw.includes("MODEL_PROVIDER_ERROR") || raw.includes("后端处理失败") || raw.includes("502")) {
    return "模型调用失败：供应商暂不可用、Key 无效或模型返回异常。请测试模型连接后重试。";
  }
  if (raw.includes("REPORT_VALIDATION_FAILED")) {
    return "报告校验失败：有发言引用了无效证据，系统未把报告标记为正式完成。";
  }
  return raw || fallback;
}

function personaText(agent: { persona?: Record<string, unknown> }, key: string) {
  const value = agent.persona?.[key];
  if (typeof value === "string" && value.trim()) return value;
  if (typeof value === "number") return String(value);
  return "未标记";
}

function GamePanel({ title, icon, children }: { title: string; icon: ReactNode; children: ReactNode }) {
  return (
    <section className="game-panel layer-card">
      <div className="game-panel-title">{icon}<span>{title}</span></div>
      <div className="p-4">{children}</div>
    </section>
  );
}

function NumberField(props: { label: string; value: number; min: number; max: number; step: number; onChange: (value: number) => void }) {
  return (
    <label className="game-label">
      {props.label}
      <input
        className="game-input mt-1"
        type="number"
        min={props.min}
        max={props.max}
        step={props.step}
        value={props.value}
        onChange={(event) => props.onChange(Number(event.target.value))}
      />
    </label>
  );
}

function ModelSelect(props: { label: string; value: string; models: ModelConnection["models"]; onChange: (value: string) => void }) {
  return (
    <label className="game-label text-xs">
      {props.label}
      <select className="game-select mt-1" value={props.value} onChange={(event) => props.onChange(event.target.value)}>
        {props.models.length ? props.models.map((model) => (
          <option key={model.id} value={model.provider_model_id}>{model.display_name}</option>
        )) : <option value="">暂无模型</option>}
      </select>
    </label>
  );
}

function Badge({ label, value }: { label: string; value: string }) {
  return (
    <div className="pixel-badge">
      <div>{label}</div>
      <strong>{value}</strong>
    </div>
  );
}

function StatusPill({ label }: { label: string }) {
  return <span className="game-pill">{label}</span>;
}

function formatStatement(value: string) {
  return value.replace(/\n+/g, "  ");
}

function cleanStatement(value: string) {
  let text = value.trim();
  const openingMatch = text.match(/^初始观点[:：][\s\S]*?(?:\n|$)回应讨论[:：]\s*/);
  if (openingMatch) {
    text = text.slice(openingMatch[0].length).trim();
  }
  return text
    .replace(/^回应讨论[:：]\s*/, "")
    .replace(/^讨论回应[:：]\s*/, "")
    .trim();
}

function ReportMarkdown({ markdown }: { markdown: string }) {
  const blocks = parseReportMarkdown(markdown);
  return (
    <div className="report-scroll report-markdown rounded-xl bg-[#fffaf0] p-3 text-xs font-semibold leading-5 text-[#634126]">
      {blocks.map((block, index) => {
        if (block.type === "heading") {
          return <h3 key={index}>{renderInlineReportText(block.text)}</h3>;
        }
        if (block.type === "list") {
          return (
            <ul key={index}>
              {block.items.map((item, itemIndex) => (
                <li key={itemIndex}>{renderInlineReportText(item)}</li>
              ))}
            </ul>
          );
        }
        if (block.type === "table") {
          const [head, ...rows] = block.rows;
          return (
            <div className="report-table-wrap" key={index}>
              <table>
                <thead>
                  <tr>{head.map((cell, cellIndex) => <th key={cellIndex}>{renderInlineReportText(cell)}</th>)}</tr>
                </thead>
                <tbody>
                  {rows.map((row, rowIndex) => (
                    <tr key={rowIndex}>{row.map((cell, cellIndex) => <td key={cellIndex}>{renderInlineReportText(cell)}</td>)}</tr>
                  ))}
                </tbody>
              </table>
            </div>
          );
        }
        return <p key={index}>{renderInlineReportText(block.text)}</p>;
      })}
    </div>
  );
}

type ReportBlock =
  | { type: "heading"; text: string }
  | { type: "paragraph"; text: string }
  | { type: "list"; items: string[] }
  | { type: "table"; rows: string[][] };

function parseReportMarkdown(markdown: string): ReportBlock[] {
  const blocks: ReportBlock[] = [];
  const lines = markdown.split(/\r?\n/);
  for (let index = 0; index < lines.length;) {
    const line = lines[index].trim();
    if (!line) {
      index += 1;
      continue;
    }
    if (line.startsWith("## ")) {
      blocks.push({ type: "heading", text: line.slice(3).trim() });
      index += 1;
      continue;
    }
    if (line.startsWith("- ")) {
      const items: string[] = [];
      while (index < lines.length && lines[index].trim().startsWith("- ")) {
        items.push(lines[index].trim().slice(2).trim());
        index += 1;
      }
      blocks.push({ type: "list", items });
      continue;
    }
    if (line.startsWith("|")) {
      const rows: string[][] = [];
      while (index < lines.length && lines[index].trim().startsWith("|")) {
        const row = lines[index].trim();
        const cells = row.slice(1, row.endsWith("|") ? -1 : undefined).split("|").map((cell) => cell.trim());
        if (!cells.every((cell) => /^:?-{2,}:?$/.test(cell))) rows.push(cells);
        index += 1;
      }
      if (rows.length) blocks.push({ type: "table", rows });
      continue;
    }
    blocks.push({ type: "paragraph", text: line });
    index += 1;
  }
  return blocks;
}

function renderInlineReportText(text: string) {
  const anchorMatch = text.match(/^<a id="([^"]+)"><\/a>(.*)$/);
  const anchorId = anchorMatch?.[1];
  const content = anchorMatch ? anchorMatch[2] : text;
  const nodes: ReactNode[] = [];
  const pattern = /\[([^\]]+)\]\(#([^)]+)\)/g;
  let cursor = 0;
  for (const match of content.matchAll(pattern)) {
    if (match.index > cursor) nodes.push(content.slice(cursor, match.index));
    nodes.push(
      <a className="report-evidence-link" href={`#${match[2]}`} key={`${match[2]}-${match.index}`}>
        {match[1]}
      </a>
    );
    cursor = match.index + match[0].length;
  }
  if (cursor < content.length) nodes.push(content.slice(cursor));
  return (
    <>
      {anchorId ? <span id={anchorId} className="report-anchor" /> : null}
      {nodes.length ? nodes : content}
    </>
  );
}
