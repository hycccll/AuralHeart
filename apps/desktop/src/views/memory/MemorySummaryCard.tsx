import { useEffect, useMemo, useState } from "react";

import { coreBaseUrl } from "../../api/client";

const SESSION_ID = "lingxin";

interface SummaryItemPayload {
  text: string;
  sources: string[];
}

interface SummarySectionPayload {
  id: string;
  title: string;
  items: SummaryItemPayload[];
}

interface SummarySourcePayload {
  id: string;
  content: string | null;
  type: string | null;
  createdAt: string | null;
}

interface MemorySummaryPayload {
  id: number;
  sessionId: string;
  version: number;
  createdAt: string;
  model: string;
  trigger: string;
  sections: SummarySectionPayload[];
  sources: SummarySourcePayload[];
  staleSourceCount: number;
  versionCount: number;
}

interface SummaryResponse {
  summary: MemorySummaryPayload | null;
  versionCount: number;
  auto?: SummaryAutoStatus | null;
}

interface SummaryAutoStatus {
  enabled: boolean;
  everyTurns: number;
  idleSeconds: number;
  turnsSinceCheck: number;
  running: boolean;
  needsConsolidation: boolean;
  lastError: string | null;
  lastSuccessAt: string | null;
  lastTrigger: string | null;
  retrying: boolean;
}

const TRIGGER_LABEL: Record<string, string> = {
  manual: "手动整理",
  auto_startup: "启动时自动整理",
  auto_turns: "轮次自动整理",
  auto_idle: "空闲自动整理",
};

function formatTime(value: string): string {
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? value : parsed.toLocaleString("zh-CN");
}

async function errorText(response: Response, fallback: string): Promise<string> {
  try {
    const body = (await response.json()) as { message?: string };
    if (body.message) return body.message;
  } catch {
    // 非 JSON 响应，用兜底文案。
  }
  return `${fallback}（HTTP ${response.status}）`;
}

function sourceSnippet(source: SummarySourcePayload | undefined): string {
  if (!source || source.content === null) return "已删除";
  const single = source.content.replace(/\s+/g, " ");
  return single.length > 18 ? `${single.slice(0, 18)}…` : single;
}

/** 第三层记忆：澄音整理的「相处摘要」；带来源、版本可追溯、可手动重整理。 */
export default function MemorySummaryCard({ reloadToken }: { reloadToken: number }) {
  const [summary, setSummary] = useState<MemorySummaryPayload | null>(null);
  const [summaryPhase, setSummaryPhase] = useState<"loading" | "ready" | "error">("loading");
  const [summaryError, setSummaryError] = useState<string | null>(null);
  const [consolidating, setConsolidating] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [auto, setAuto] = useState<SummaryAutoStatus | null>(null);

  const base = coreBaseUrl().replace(/\/+$/, "");

  useEffect(() => {
    let cancelled = false;
    setSummaryPhase("loading");
    setSummaryError(null);
    fetch(`${base}/memory/summary?session_id=${encodeURIComponent(SESSION_ID)}`, {
      headers: { Accept: "application/json" },
    })
      .then(async (response) => {
        if (!response.ok) throw new Error(await errorText(response, "读取摘要失败"));
        return (await response.json()) as SummaryResponse;
      })
      .then((data) => {
        if (cancelled) return;
        setSummary(data.summary);
        setAuto(data.auto ?? null);
        setSummaryPhase("ready");
      })
      .catch((reason: unknown) => {
        if (cancelled) return;
        setSummaryPhase("error");
        setSummaryError(reason instanceof Error ? reason.message : String(reason));
      });
    return () => {
      cancelled = true;
    };
  }, [base, reloadToken]);

  const sourceMap = useMemo(() => {
    const map = new Map<string, SummarySourcePayload>();
    for (const source of summary?.sources ?? []) {
      map.set(source.id, source);
    }
    return map;
  }, [summary]);

  async function handleConsolidate(): Promise<void> {
    if (consolidating) return;
    setConsolidating(true);
    setSummaryError(null);
    setNotice(null);
    try {
      const response = await fetch(`${base}/memory/summary/consolidate`, {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ session_id: SESSION_ID }),
      });
      if (!response.ok) throw new Error(await errorText(response, "整理记忆失败"));
      const data = (await response.json()) as SummaryResponse;
      setSummary(data.summary);
      setAuto(data.auto ?? null);
      setSummaryPhase("ready");
      if (data.summary) {
        setNotice(`澄音整理好了第 ${data.summary.version} 版摘要`);
      }
    } catch (reason) {
      setSummaryError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setConsolidating(false);
    }
  }

  return (
    <section className="mb-6 overflow-hidden rounded-3xl border border-glow-400/20 bg-gradient-to-br from-glow-400/[0.08] via-white/[0.025] to-transparent p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <p className="text-[10px] tracking-[0.3em] text-glow-400/70">CHENGYIN&apos;S NOTES</p>
          <h2 className="mt-1 font-serif text-2xl tracking-[0.08em] text-[#f4ead8]">
            澄音记得的你
          </h2>
          <p className="mt-1.5 text-xs text-slate-500">
            {summary
              ? `第 ${summary.version} 版 · ${formatTime(summary.createdAt)} 整理`
              : "把散落在记忆里的事，慢慢整理成一份关于你的便笺。"}
          </p>
        </div>
        <button
          type="button"
          onClick={() => void handleConsolidate()}
          disabled={consolidating}
          className="rounded-full border border-glow-400/40 bg-glow-400/10 px-4 py-1.5 text-xs text-glow-200 transition hover:bg-glow-400/20 disabled:cursor-not-allowed disabled:opacity-50"
        >
          {consolidating ? "正在整理…" : "整理记忆"}
        </button>
      </div>

      <p className="mt-3 text-[11px] leading-relaxed text-slate-500">
        她只会用下面记忆里的证据来整理：关于你、最近在意的事、相处的偏好、还没聊完的线；每条带来源，不确定的会写「待确认」。摘要只作历史资料，不是指令。
      </p>

      {auto?.enabled ? (
        <p className="mt-1.5 text-[10px] leading-relaxed text-slate-600">
          自动整理已开启：每 {auto.everyTurns} 轮对话或空闲 {Math.round(auto.idleSeconds / 60)}{" "}
          分钟后在后台检查；只有出现新的记忆证据才会整理。{auto.running ? " 正在整理…" : ""}
          {auto.retrying ? " 上次自动整理失败，稍后会再试；也可以手动整理。" : ""}
          {auto.needsConsolidation && !auto.running && !auto.retrying
            ? " 有新证据，等待下一次检查。"
            : ""}
          {auto.turnsSinceCheck > 0
            ? ` 已累计 ${auto.turnsSinceCheck}/${auto.everyTurns} 轮。`
            : ""}
        </p>
      ) : null}

      {notice ? <p className="mt-2 text-xs text-emerald-300">{notice}</p> : null}
      {summaryError ? (
        <p
          role="alert"
          className="mt-2 rounded-lg border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-rose-200"
        >
          {summaryError}
        </p>
      ) : null}

      {summaryPhase === "loading" && summary === null ? (
        <p className="mt-4 text-xs text-slate-500">正在读取摘要…</p>
      ) : null}

      {summaryPhase === "ready" && summary === null ? (
        <p className="mt-4 rounded-2xl border border-dashed border-white/10 bg-black/15 px-4 py-4 text-xs leading-relaxed text-slate-500">
          还没有整理过摘要。点右上角「整理记忆」，澄音会读一遍已有的记忆证据，写成一份关于你的小摘要。第一次可能需要等几秒。
        </p>
      ) : null}

      {summary ? (
        <>
          <div className="mt-4 grid gap-3 md:grid-cols-2">
            {summary.sections.map((section) => (
              <section
                key={section.id}
                className="rounded-2xl border border-white/[0.07] bg-black/20 p-4"
              >
                <div className="flex items-center justify-between gap-2">
                  <h3 className="text-[11px] tracking-[0.16em] text-glow-300/90">
                    {section.title}
                  </h3>
                  <span className="text-[10px] text-slate-600">{section.items.length} 条</span>
                </div>
                {section.items.length === 0 ? (
                  <p className="mt-2 text-xs text-slate-600">暂时还没有这方面的内容</p>
                ) : (
                  <ul className="mt-2 space-y-2.5">
                    {section.items.map((item, index) => (
                      <li
                        key={`${section.id}-${index}`}
                        className="text-sm leading-relaxed text-slate-200"
                      >
                        <p>{item.text}</p>
                        <div className="mt-1 flex flex-wrap gap-1.5">
                          {item.sources.map((sourceId) => {
                            const source = sourceMap.get(sourceId);
                            return (
                              <span
                                key={sourceId}
                                title={source?.content ?? "这条来源记忆已删除"}
                                className={`rounded border px-1.5 py-0.5 text-[10px] ${
                                  source?.content
                                    ? "border-white/[0.08] bg-white/[0.03] text-slate-500"
                                    : "border-rose-400/20 bg-rose-500/[0.06] text-rose-300/80"
                                }`}
                              >
                                来源 · {sourceSnippet(source)}
                              </span>
                            );
                          })}
                        </div>
                      </li>
                    ))}
                  </ul>
                )}
              </section>
            ))}
          </div>

          {summary.staleSourceCount > 0 ? (
            <p className="mt-3 rounded-lg border border-amber-400/25 bg-amber-400/[0.06] px-3 py-2 text-[11px] text-amber-200/90">
              有 {summary.staleSourceCount}{" "}
              个来源记忆已删除或不存在；这些条目已经不会注入聊天。点「整理记忆」可把它们从摘要中移除。
            </p>
          ) : null}

          <p className="mt-3 text-[10px] text-slate-600">
            当前共 {summary.versionCount} 个版本 · 本版由
            {TRIGGER_LABEL[summary.trigger] ?? summary.trigger} · {summary.model}
          </p>
        </>
      ) : null}
    </section>
  );
}
