import { useEffect, useState } from "react";

import { coreBaseUrl } from "../api/client";
import { TIME_BANDS, setTimePreview, useTimeOfDay } from "../app/timeOfDay";

const SESSION_ID = "lingxin";

interface DebugMessage {
  role: string;
  content: string;
}

interface DebugCandidate {
  id: string;
  content: string;
  type: string;
  sourceTag: string;
  createdAt: string;
  importance: number;
  score: number;
}

interface DebugTrace {
  turnId: string;
  sessionId: string;
  createdAt: string;
  userTexts: string[];
  proactive: boolean;
  intent: string;
  model: string;
  context: DebugMessage[];
  contextObservation?: {
    windowTokens?: number;
    totalTokens?: number;
    layers?: Record<string, number>;
    compressedLayers?: string[];
  } | null;
  retrieval: DebugCandidate[];
  reasoning: string;
  bubbles: string[];
  feeling?: Record<string, unknown> | null;
  finishReason?: string | null;
  toolCalls?: { name: string; arguments: string; result: string }[];
}

interface DebugTracesResponse {
  enabled: boolean;
  traces: DebugTrace[];
}

const ROLE_LABEL: Record<string, string> = {
  system: "system",
  user: "用户",
  assistant: "澄音",
};

async function errorText(response: Response, fallback: string): Promise<string> {
  try {
    const body = (await response.json()) as { message?: string };
    if (body.message) return body.message;
  } catch {
    // 非 JSON 响应，用兜底文案。
  }
  return `${fallback}（HTTP ${response.status}）`;
}

function formatTime(value: string): string {
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? value : parsed.toLocaleString("zh-CN");
}

function layerSummary(trace: DebugTrace): string {
  const layers = trace.contextObservation?.layers;
  if (!layers) return "";
  return Object.entries(layers)
    .map(([name, count]) => `${name} ${count}`)
    .join(" · ");
}

function ContextBlock({ message }: { message: DebugMessage }) {
  return (
    <div className="rounded-lg border border-night-800 bg-night-950/70 p-2.5">
      <div className="mb-1 text-[10px] uppercase tracking-wide text-slate-500">
        {ROLE_LABEL[message.role] ?? message.role}
      </div>
      <pre className="whitespace-pre-wrap break-words font-sans text-[12px] leading-relaxed text-slate-300">
        {message.content}
      </pre>
    </div>
  );
}

export default function DebugView() {
  const [data, setData] = useState<DebugTracesResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [reloadToken, setReloadToken] = useState(0);
  const [clearing, setClearing] = useState(false);
  const timeOfDay = useTimeOfDay();
  const base = coreBaseUrl().replace(/\/+$/, "");

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    fetch(`${base}/debug/traces?limit=10&session_id=${encodeURIComponent(SESSION_ID)}`, {
      headers: { Accept: "application/json" },
    })
      .then(async (response) => {
        if (!response.ok) throw new Error(await errorText(response, "读取调试记录失败"));
        return (await response.json()) as DebugTracesResponse;
      })
      .then((payload) => {
        if (cancelled) return;
        setData(payload);
        setLoading(false);
      })
      .catch((reason: unknown) => {
        if (cancelled) return;
        setError(reason instanceof Error ? reason.message : String(reason));
        setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [base, reloadToken]);

  async function handleClear(): Promise<void> {
    if (!window.confirm("清空内存里的全部调试记录吗？")) return;
    setClearing(true);
    try {
      const response = await fetch(`${base}/debug/traces`, { method: "DELETE" });
      if (!response.ok) throw new Error(await errorText(response, "清空失败"));
      setReloadToken((token) => token + 1);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setClearing(false);
    }
  }

  return (
    <main className="mx-auto w-full max-w-6xl px-6 py-7 lg:px-10 lg:py-9">
      <header className="mb-5 flex flex-wrap items-start justify-between gap-3">
        <div>
          <p className="text-[10px] tracking-[0.32em] text-glow-400/70">DEBUG</p>
          <h1 className="mt-1 font-serif text-3xl font-light tracking-[0.18em] text-[#f2e5ce]">
            调试
          </h1>
          <p className="mt-2 text-xs leading-relaxed text-slate-500">
            仅本机内存、最近 10 轮；只在「设置 →
            调试模式」开启时采集。含提示词与思考原文，请勿截图外传。
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => setReloadToken((token) => token + 1)}
            className="rounded-full border border-night-700 px-3 py-1 text-xs text-slate-300 hover:border-glow-400/50"
          >
            刷新
          </button>
          <button
            type="button"
            onClick={() => void handleClear()}
            disabled={clearing || !data?.enabled}
            className="rounded-full border border-rose-500/30 px-3 py-1 text-xs text-rose-300 hover:bg-rose-500/10 disabled:opacity-40"
          >
            {clearing ? "清空中…" : "清空"}
          </button>
        </div>
      </header>

      <div className="mb-4 flex flex-wrap items-center gap-2 rounded-xl border border-night-700 bg-night-900/60 p-3 text-[11px] text-slate-400">
        <span className="mr-1">
          背景时段：{timeOfDay.label}
          {timeOfDay.preview ? "（调试预览中）" : "（跟随本机时间）"}
        </span>
        {TIME_BANDS.map((band) => (
          <button
            key={band.id}
            type="button"
            onClick={() => setTimePreview(band.id)}
            className={`rounded-full border px-2.5 py-1 transition ${
              timeOfDay.id === band.id
                ? "border-glow-400/50 bg-glow-400/10 text-glow-300"
                : "border-white/10 text-slate-400 hover:border-glow-400/40 hover:text-glow-300"
            }`}
          >
            {band.label}
          </button>
        ))}
        <button
          type="button"
          onClick={() => setTimePreview(null)}
          className="rounded-full border border-white/10 px-2.5 py-1 text-slate-400 transition hover:border-glow-400/40 hover:text-glow-300"
        >
          跟随现实时间
        </button>
      </div>

      {loading ? <p className="text-sm text-slate-500">正在读取调试记录…</p> : null}
      {error ? (
        <p
          role="alert"
          className="rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-200"
        >
          {error}
        </p>
      ) : null}

      {!loading && data && !data.enabled ? (
        <div className="rounded-xl border border-night-700 bg-night-900/60 p-5 text-sm text-slate-400">
          <p className="text-slate-300">调试模式未开启。</p>
          <p className="mt-2 text-xs text-slate-500">
            去「设置」勾选「调试模式（记录上下文与思考）」并保存，然后回聊天页发一条消息，再回到这里点刷新。
          </p>
        </div>
      ) : null}

      {!loading && data?.enabled && data.traces.length === 0 ? (
        <p className="text-sm text-slate-500">
          调试模式已开启，但还没有记录。去聊天页发一条消息后再回来点刷新。
        </p>
      ) : null}

      <div className="space-y-5">
        {data?.enabled &&
          data.traces.map((trace, index) => (
            <article
              key={trace.turnId}
              className="rounded-xl border border-night-700 bg-night-900/50 p-4 text-sm text-slate-300"
            >
              <header className="mb-2 flex flex-wrap items-baseline gap-x-3 gap-y-1 text-[11px] text-slate-500">
                <span>{formatTime(trace.createdAt)}</span>
                <span>意图：{trace.intent || "—"}</span>
                <span>模型：{trace.model || "—"}</span>
                {trace.proactive ? <span>主动消息</span> : null}
                {trace.finishReason ? <span>finish={trace.finishReason}</span> : null}
              </header>

              <div className="mb-2 rounded-lg border border-glow-400/20 bg-glow-400/5 px-3 py-2 text-sm text-slate-200">
                {trace.userTexts.length > 0
                  ? trace.userTexts.join(" / ")
                  : "（主动消息，无用户输入）"}
              </div>

              {trace.contextObservation ? (
                <p className="mb-2 text-[11px] text-slate-500">
                  tokens {trace.contextObservation.totalTokens ?? "?"} /{" "}
                  {trace.contextObservation.windowTokens ?? "?"} · {layerSummary(trace)}
                  {trace.contextObservation.compressedLayers?.length
                    ? ` · 压缩层：${trace.contextObservation.compressedLayers.join(", ")}`
                    : ""}
                </p>
              ) : null}

              <details className="mb-2" open={index === 0}>
                <summary className="cursor-pointer text-xs text-glow-300">
                  上下文注入（{trace.context.length} 条消息）
                </summary>
                <div className="mt-2 space-y-2">
                  {trace.context.map((message, messageIndex) => (
                    <ContextBlock key={`${trace.turnId}-${messageIndex}`} message={message} />
                  ))}
                </div>
              </details>

              <details className="mb-2" open={index === 0}>
                <summary className="cursor-pointer text-xs text-glow-300">
                  检索内容（{trace.retrieval.length} 条候选）
                </summary>
                {trace.retrieval.length === 0 ? (
                  <p className="mt-2 text-xs text-slate-500">
                    本轮未查记忆，或没有检索到候选（闲聊/无命中/被压制）。
                  </p>
                ) : (
                  <ul className="mt-2 space-y-2">
                    {trace.retrieval.map((candidate) => (
                      <li
                        key={candidate.id}
                        className="rounded-lg border border-night-800 bg-night-950/70 p-2.5"
                      >
                        <div className="mb-1 flex flex-wrap gap-x-2 text-[10px] text-slate-500">
                          <span>{candidate.sourceTag}</span>
                          <span>{candidate.type}</span>
                          <span>score={candidate.score.toFixed(3)}</span>
                          <span>importance={candidate.importance.toFixed(2)}</span>
                          <span>{candidate.id.slice(0, 14)}</span>
                        </div>
                        <p className="text-[12px] text-slate-300">{candidate.content}</p>
                      </li>
                    ))}
                  </ul>
                )}
              </details>

              <details className="mb-2" open={index === 0}>
                <summary className="cursor-pointer text-xs text-glow-300">
                  模型思考（{trace.reasoning.length} 字）
                </summary>
                {trace.reasoning ? (
                  <pre className="mt-2 whitespace-pre-wrap break-words rounded-lg border border-night-800 bg-night-950/70 p-2.5 font-sans text-[12px] leading-relaxed text-slate-400">
                    {trace.reasoning}
                  </pre>
                ) : (
                  <p className="mt-2 text-xs text-slate-500">
                    本轮模型没有返回 reasoning 原文（deepseek-chat 等非推理模型通常为空）。
                  </p>
                )}
              </details>

              {trace.toolCalls && trace.toolCalls.length > 0 ? (
                <details className="mb-2" open={index === 0}>
                  <summary className="cursor-pointer text-xs text-glow-300">
                    工具调用（{trace.toolCalls.length}）
                  </summary>
                  <div className="mt-2 space-y-2">
                    {trace.toolCalls.map((call, callIndex) => (
                      <div
                        key={`${trace.turnId}-tool-${callIndex}`}
                        className="rounded-lg border border-night-800 bg-night-950/70 p-2.5 text-[11px]"
                      >
                        <div className="mb-1 text-glow-300">{call.name}</div>
                        <pre className="whitespace-pre-wrap break-words text-slate-500">
                          args: {call.arguments}
                        </pre>
                        <pre className="mt-1 whitespace-pre-wrap break-words text-slate-400">
                          result: {call.result}
                        </pre>
                      </div>
                    ))}
                  </div>
                </details>
              ) : null}

              <details open={index === 0}>
                <summary className="cursor-pointer text-xs text-glow-300">
                  回复气泡（{trace.bubbles.length}）· feeling
                </summary>
                <div className="mt-2 space-y-1 text-[12px] text-slate-300">
                  {trace.bubbles.length === 0 ? <p className="text-slate-500">（无正文）</p> : null}
                  {trace.bubbles.map((bubble, bubbleIndex) => (
                    <p key={bubbleIndex} className="rounded bg-night-950/60 px-2 py-1">
                      {bubble}
                    </p>
                  ))}
                  <pre className="mt-2 whitespace-pre-wrap break-words text-[11px] text-slate-500">
                    {trace.feeling
                      ? JSON.stringify(trace.feeling, null, 2)
                      : "（本轮未解析到 feeling）"}
                  </pre>
                </div>
              </details>
            </article>
          ))}
      </div>
    </main>
  );
}
