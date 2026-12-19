import { useEffect, useMemo, useState } from "react";

import { coreBaseUrl } from "../api/client";
import MemorySummaryCard from "./memory/MemorySummaryCard";

const SESSION_ID = "lingxin";

interface MemoryItem {
  id: string;
  sessionId: string;
  content: string;
  type: string;
  sourceTag: string;
  importance: number;
  createdAt: string;
  lastRecalledAt: string | null;
  recallCount: number;
}

const SOURCE_LABEL: Record<string, string> = {
  remembered_fact: "记得",
  reconstructed_detail: "重建",
  inferred_detail: "推断",
};

const TYPE_LABEL: Record<string, string> = {
  fact: "事实",
  event: "事件",
  emotion: "情绪",
  smalltalk: "闲聊",
};

function sourceClass(tag: string): string {
  if (tag === "reconstructed_detail") return "border-amber-400/40 bg-amber-400/10 text-amber-200";
  if (tag === "inferred_detail") return "border-fuchsia-400/40 bg-fuchsia-400/10 text-fuchsia-200";
  return "border-glow-400/40 bg-glow-400/10 text-glow-200";
}

function importanceLabel(value: number): string {
  if (value >= 0.7) return "高";
  if (value >= 0.4) return "中";
  return "低";
}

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

export default function MemoryView() {
  const [memories, setMemories] = useState<MemoryItem[]>([]);
  const [phase, setPhase] = useState<"loading" | "ready" | "error">("loading");
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [tag, setTag] = useState("all");
  const [busy, setBusy] = useState<string | null>(null);
  const [reloadToken, setReloadToken] = useState(0);

  const base = coreBaseUrl().replace(/\/+$/, "");

  useEffect(() => {
    let cancelled = false;
    setPhase("loading");
    setError(null);
    fetch(`${base}/memories?session_id=${encodeURIComponent(SESSION_ID)}`, {
      headers: { Accept: "application/json" },
    })
      .then(async (response) => {
        if (!response.ok) throw new Error(await errorText(response, "读取记忆失败"));
        return (await response.json()) as { memories: MemoryItem[] };
      })
      .then((data) => {
        if (cancelled) return;
        setMemories(data.memories);
        setPhase("ready");
      })
      .catch((reason: unknown) => {
        if (cancelled) return;
        setPhase("error");
        setError(reason instanceof Error ? reason.message : String(reason));
      });
    return () => {
      cancelled = true;
    };
  }, [base, reloadToken]);

  const visible = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return memories.filter((memory) => {
      if (tag !== "all" && memory.sourceTag !== tag) return false;
      if (needle && !memory.content.toLowerCase().includes(needle)) return false;
      return true;
    });
  }, [memories, query, tag]);

  async function handleDelete(memory: MemoryItem): Promise<void> {
    const confirmed = window.confirm(
      `确定删除这条记忆吗？\n\n${memory.content.slice(0, 160)}\n\n删除后不可恢复。`,
    );
    if (!confirmed) return;
    setBusy(memory.id);
    setNotice(null);
    try {
      const response = await fetch(`${base}/memories/${encodeURIComponent(memory.id)}`, {
        method: "DELETE",
      });
      if (!response.ok) throw new Error(await errorText(response, "删除失败"));
      setMemories((current) => current.filter((item) => item.id !== memory.id));
      setReloadToken((token) => token + 1);
      setNotice("已删除这条记忆");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    } finally {
      setBusy(null);
    }
  }

  async function handleExport(): Promise<void> {
    setNotice(null);
    try {
      const response = await fetch(
        `${base}/memories/export?session_id=${encodeURIComponent(SESSION_ID)}`,
      );
      if (!response.ok) throw new Error(await errorText(response, "导出失败"));
      const blob = new Blob([JSON.stringify(await response.json(), null, 2)], {
        type: "application/json",
      });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = `auralheart-memories-${new Date().toISOString().slice(0, 10)}.json`;
      link.click();
      URL.revokeObjectURL(url);
      setNotice("已导出记忆文件");
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason));
    }
  }

  return (
    <main className="mx-auto w-full max-w-6xl px-6 py-7 lg:px-10 lg:py-9">
      <header className="mb-6 flex flex-wrap items-start justify-between gap-3">
        <div>
          <p className="text-[10px] tracking-[0.32em] text-glow-400/70">MEMORY</p>
          <h1 className="mt-1 font-serif text-3xl font-light tracking-[0.18em] text-[#f2e5ce]">
            记忆
          </h1>
          <p className="mt-2 text-xs leading-relaxed text-slate-500">
            她记住的事 · 共 {memories.length} 条 · 当前显示 {visible.length} 条
            <span className="mt-1 block text-slate-600">
              原文只追加；删除需要你确认，导出为 JSON 文件。
            </span>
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
            onClick={() => void handleExport()}
            className="rounded-full border border-glow-400/40 bg-glow-400/10 px-3 py-1 text-xs text-glow-200 hover:bg-glow-400/20"
          >
            导出
          </button>
        </div>
      </header>

      <MemorySummaryCard reloadToken={reloadToken} />

      <div className="mb-5 flex flex-wrap gap-2">
        <input
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder="搜索记忆内容…"
          className="min-w-[14rem] flex-1 rounded-xl border border-white/10 bg-black/25 px-3.5 py-2 text-sm text-slate-100 placeholder:text-slate-600 focus:border-glow-400/60 focus:outline-none"
        />
        <select
          value={tag}
          onChange={(event) => setTag(event.target.value)}
          className="rounded-xl border border-white/10 bg-black/25 px-3.5 py-2 text-sm text-slate-200 focus:border-glow-400/60 focus:outline-none"
        >
          <option value="all">全部来源</option>
          <option value="remembered_fact">记得</option>
          <option value="reconstructed_detail">重建</option>
          <option value="inferred_detail">推断</option>
        </select>
      </div>

      {notice ? <p className="mb-3 text-xs text-emerald-300">{notice}</p> : null}
      {error ? (
        <div
          role="alert"
          className="mb-3 flex items-center justify-between gap-3 rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-200"
        >
          <span>{error}</span>
          <button type="button" onClick={() => setError(null)} aria-label="关闭错误">
            ×
          </button>
        </div>
      ) : null}

      {phase === "loading" ? <p className="text-sm text-slate-500">正在读取记忆…</p> : null}
      {phase === "error" ? (
        <p className="text-sm text-slate-500">
          记忆列表读取失败；确认 core 服务已启动后可刷新重试。
        </p>
      ) : null}
      {phase === "ready" && memories.length === 0 ? (
        <p className="text-sm text-slate-500">还没有记忆。聊几句之后，她会慢慢记住。</p>
      ) : null}
      {phase === "ready" && memories.length > 0 && visible.length === 0 ? (
        <p className="text-sm text-slate-500">没有符合筛选条件的记忆。</p>
      ) : null}

      <ul className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
        {visible.map((memory) => (
          <li
            key={memory.id}
            className="flex flex-col rounded-2xl border border-white/[0.08] bg-white/[0.035] p-4 text-sm transition hover:border-glow-400/20"
          >
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px]">
              <span className={`rounded border px-1.5 py-0.5 ${sourceClass(memory.sourceTag)}`}>
                {SOURCE_LABEL[memory.sourceTag] ?? memory.sourceTag}
              </span>
              <span className="text-slate-500">{TYPE_LABEL[memory.type] ?? memory.type}</span>
              <span className="text-slate-500">重要度：{importanceLabel(memory.importance)}</span>
              <span className="text-slate-600">{formatTime(memory.createdAt)}</span>
              {memory.recallCount > 0 ? (
                <span className="text-slate-600">被想起 {memory.recallCount} 次</span>
              ) : null}
              <button
                type="button"
                disabled={busy === memory.id}
                onClick={() => void handleDelete(memory)}
                className="ml-auto rounded border border-rose-500/30 px-2 py-0.5 text-[11px] text-rose-300 hover:bg-rose-500/10 disabled:opacity-40"
              >
                {busy === memory.id ? "删除中…" : "删除"}
              </button>
            </div>
            <p className="mt-3 whitespace-pre-wrap break-words leading-relaxed text-slate-100">
              {memory.content}
            </p>
          </li>
        ))}
      </ul>
    </main>
  );
}
