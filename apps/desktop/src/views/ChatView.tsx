import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";

import type { WsPhase } from "../api/wsClient";
import { chatEmptyText, settingsChatState, type ChatSettingsState } from "../chat/chatEmptyState";
import {
  cancelCurrentTurn,
  connectChat,
  retryLastMessage,
  sendChatMessage,
} from "../chat/chatRuntime";
import { loadEarlierHistory, loadInitialHistory } from "../chat/history";
import CharacterPlaceholder from "../components/CharacterPlaceholder";
import { StatusBadge, type BadgeTone } from "../components/StatusBadge";
import { settingsRepository } from "../settings/settings";
import { MOOD_LABELS, useAppStore } from "../store/appStore";
import { describeToolActivity, useChatStore, type ChatMessage } from "../store/chatStore";

const PHASE_TEXT: Record<WsPhase, string> = {
  idle: "未连接",
  connecting: "连接中…",
  open: "已连接",
  reconnecting: "重连中…",
  closed: "已断开",
};

const PHASE_TONE: Record<WsPhase, BadgeTone> = {
  idle: "neutral",
  connecting: "warn",
  open: "ok",
  reconnecting: "warn",
  closed: "error",
};

const MESSAGE_STATUS_TEXT: Partial<Record<ChatMessage["status"], string>> = {
  cancelled: "已取消",
  interrupted: "连接中断",
  error: "本轮失败",
};

function MessageBubble({ message }: { message: ChatMessage }) {
  const isUser = message.role === "user";
  const statusText = MESSAGE_STATUS_TEXT[message.status];
  return (
    <div className={`flex ${isUser ? "justify-end" : "justify-start"}`}>
      <div
        className={`max-w-[85%] rounded-2xl border px-4 py-2.5 text-sm leading-relaxed ${
          isUser
            ? "border-glow-400/30 bg-glow-400/10 text-slate-100"
            : "border-night-700 bg-night-900/80 text-slate-200"
        }`}
      >
        {message.text.length > 0 ? (
          <p className="whitespace-pre-wrap break-words">
            {message.text}
            {message.status === "streaming" ? (
              <span className="ml-0.5 animate-pulse text-glow-300">▍</span>
            ) : null}
          </p>
        ) : message.status === "streaming" ? (
          <p className="text-slate-500">正在思考…</p>
        ) : message.status === "done" ? (
          // content 为空不是错误（工具回合或全被 reasoning 吃掉）。
          <p className="text-slate-500">模型没有返回正文</p>
        ) : (
          <p className="text-slate-500">（无内容）</p>
        )}
        {statusText ? (
          <p
            className={`mt-1 text-[11px] ${
              message.status === "error" ? "text-rose-300" : "text-slate-500"
            }`}
          >
            {statusText}
            {message.status === "error" && message.errorLabel ? `：${message.errorLabel}` : ""}
          </p>
        ) : null}
        {message.finishReason === "length" ? (
          <p className="mt-1 text-[11px] text-amber-300">回复被截断（finish_reason=length）</p>
        ) : null}
        {!isUser && message.toolCalls.length > 0 ? (
          <details className="mt-2 text-[11px] text-slate-400" open>
            <summary className="cursor-pointer select-none text-glow-300">
              工具调用（{message.toolCalls.length}）
            </summary>
            <div className="mt-1.5 space-y-1.5">
              {message.toolCalls.map((call, callIndex) => {
                const name = typeof call.name === "string" ? call.name : "tool";
                const args = typeof call.arguments === "string" ? call.arguments : "";
                const result = typeof call.result === "string" ? call.result : "";
                return (
                  <div
                    key={`${message.id}-tool-${callIndex}`}
                    className="rounded-lg border border-night-700/70 bg-night-950/60 px-2 py-1.5"
                  >
                    <div className="text-glow-300">{name}</div>
                    <pre className="mt-1 whitespace-pre-wrap break-words font-sans text-slate-500">
                      参数：{args || "（空）"}
                    </pre>
                    <pre className="mt-1 whitespace-pre-wrap break-words font-sans text-slate-300">
                      结果：{result || "（空）"}
                    </pre>
                  </div>
                );
              })}
            </div>
          </details>
        ) : null}
      </div>
    </div>
  );
}

/** 聊天主界面（F2 / T2-5）：消息列表、流式渲染、停止、重试与连接状态。 */
export default function ChatView() {
  const mood = useAppStore((state) => state.mood);
  const messages = useChatStore((state) => state.messages);
  const phase = useChatStore((state) => state.phase);
  const streaming = useChatStore((state) => state.streaming);
  const error = useChatStore((state) => state.error);
  const notice = useChatStore((state) => state.notice);
  const lastTurnFailed = useChatStore((state) => state.lastTurnFailed);
  const toolActivity = useChatStore((state) => state.toolActivity);
  const clearError = useChatStore((state) => state.clearError);
  const historyLoaded = useChatStore((state) => state.historyLoaded);
  const historyLoading = useChatStore((state) => state.historyLoading);
  const historyError = useChatStore((state) => state.historyError);
  const historyHasMore = useChatStore((state) => state.historyHasMore);

  const [draft, setDraft] = useState("");
  /** 空态文案依据：GET /settings 是否已填 base_url/model（每次进入聊天页重新读）。 */
  const [settingsState, setSettingsState] = useState<ChatSettingsState>("unknown");
  const listRef = useRef<HTMLDivElement | null>(null);
  /** 「加载更早」前记下的滚动锚点；prepend 后用来恢复视觉位置。 */
  const historyAnchorRef = useRef<{ height: number; top: number } | null>(null);

  // 新消息/流式增量时贴底滚动。
  useEffect(() => {
    const list = listRef.current;
    if (!list) {
      return;
    }
    const anchor = historyAnchorRef.current;
    if (anchor !== null) {
      historyAnchorRef.current = null;
      list.scrollTop = anchor.top + (list.scrollHeight - anchor.height);
      return;
    }
    list.scrollTop = list.scrollHeight;
  }, [messages, streaming]);

  useEffect(() => {
    let cancelled = false;
    settingsRepository
      .load()
      .then((snapshot) => {
        if (!cancelled) {
          setSettingsState(settingsChatState(snapshot));
        }
      })
      .catch(() => {
        if (!cancelled) {
          // 读取失败按 unknown 处理，避免误报「先填设置」。
          setSettingsState("unknown");
        }
      });
    return () => {
      cancelled = true;
    };
  }, []);

  function handleSend(): void {
    const text = draft.trim();
    if (text.length === 0) {
      return;
    }
    if (sendChatMessage(text)) {
      setDraft("");
    }
  }

  function handleSubmit(event: FormEvent<HTMLFormElement>): void {
    event.preventDefault();
    handleSend();
  }

  function handleKeyDown(event: KeyboardEvent<HTMLTextAreaElement>): void {
    // 输入法组合中的 Enter 不发送。
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      handleSend();
    }
  }

  function handleLoadEarlier(): void {
    if (historyLoading !== null || !historyHasMore) {
      return;
    }
    const list = listRef.current;
    if (list) {
      historyAnchorRef.current = { height: list.scrollHeight, top: list.scrollTop };
    }
    void loadEarlierHistory();
  }

  function handleRetryHistory(): void {
    if (historyLoaded) {
      handleLoadEarlier();
    } else {
      void loadInitialHistory();
    }
  }

  const canRetry = lastTurnFailed && !streaming && messages.length > 0;
  const toolLine = describeToolActivity(toolActivity);
  const hasStreamingBubble = messages.some(
    (message) => message.role === "assistant" && message.status === "streaming",
  );

  return (
    <main className="mx-auto flex h-full w-full max-w-3xl flex-col px-6 py-4">
      <header className="flex flex-wrap items-center justify-between gap-3 border-b border-night-700 pb-3">
        <div className="flex items-center gap-3">
          <span className="text-xl tracking-[0.2em] text-glow-300">澄音</span>
          <StatusBadge tone={PHASE_TONE[phase]}>{PHASE_TEXT[phase]}</StatusBadge>
          <span className="text-[11px] text-slate-500">· {MOOD_LABELS[mood]}</span>
        </div>
        <div className="flex items-center gap-2 text-[11px] text-slate-500">
          {phase === "reconnecting" ? <span>连接断开，正在自动重连…</span> : null}
          {phase === "closed" || phase === "idle" ? (
            <button
              type="button"
              onClick={() => connectChat()}
              className="rounded border border-night-700 px-2 py-0.5 text-[11px] text-slate-300 transition hover:border-glow-400/50 hover:text-glow-300"
            >
              重新连接
            </button>
          ) : null}
        </div>
      </header>

      <div className="flex min-h-0 flex-1 gap-4">
        <aside className="shrink-0 self-start pt-4">
          <CharacterPlaceholder />
        </aside>

        <div
          ref={listRef}
          className="min-h-0 min-w-0 flex-1 space-y-3 overflow-y-auto py-4"
          role="log"
          aria-label="对话记录"
          aria-live="polite"
        >
          {messages.length === 0 && historyLoading === "initial" ? (
            <p className="py-10 text-center text-sm text-slate-500">正在读取历史记录…</p>
          ) : messages.length === 0 && historyError ? (
            <div className="mx-auto max-w-md space-y-2 py-10 text-center text-sm text-slate-500">
              <p role="alert" className="text-amber-300">
                历史记录加载失败：{historyError}
              </p>
              <button
                type="button"
                onClick={() => void loadInitialHistory()}
                className="rounded border border-night-700 px-3 py-1 text-xs text-slate-300 transition hover:border-glow-400/50 hover:text-glow-300"
              >
                重试加载历史
              </button>
            </div>
          ) : messages.length === 0 ? (
            <div className="mx-auto max-w-md space-y-2 py-10 text-center text-sm text-slate-500">
              <p>她还没完全醒来，但已经在听你说话了。</p>
              <p className={settingsState === "missing" ? "text-amber-300/80" : "text-slate-500"}>
                {chatEmptyText(settingsState)}
              </p>
              {settingsState === "missing" ? (
                <p className="text-[11px] text-slate-600">
                  打开顶栏「设置」，填写 base_url 与模型名并保存即可。
                </p>
              ) : null}
            </div>
          ) : (
            <>
              {historyHasMore || historyLoading === "earlier" || historyError !== null ? (
                <div className="flex flex-wrap items-center justify-center gap-2 py-1 text-[11px] text-slate-500">
                  {historyLoading === "earlier" ? <span>正在加载更早的消息…</span> : null}
                  {historyError !== null && historyLoading === null ? (
                    <>
                      <span role="alert" className="text-amber-300">
                        历史加载失败：{historyError}
                      </span>
                      <button
                        type="button"
                        onClick={handleRetryHistory}
                        className="rounded border border-night-700 px-2 py-0.5 text-slate-300 transition hover:border-glow-400/50 hover:text-glow-300"
                      >
                        重试
                      </button>
                    </>
                  ) : null}
                  {historyHasMore && historyLoading === null && historyError === null ? (
                    <button
                      type="button"
                      onClick={handleLoadEarlier}
                      className="rounded border border-night-700 px-2 py-0.5 text-slate-300 transition hover:border-glow-400/50 hover:text-glow-300"
                    >
                      加载更早的消息
                    </button>
                  ) : null}
                </div>
              ) : null}
              {messages.map((message) => (
                <MessageBubble key={message.id} message={message} />
              ))}
            </>
          )}
        </div>
      </div>

      {streaming && !hasStreamingBubble ? (
        <p className="pb-1 text-[11px] text-slate-500">对方正在输入…</p>
      ) : null}
      {toolLine ? <p className="pb-1 text-[11px] text-glow-300">{toolLine}</p> : null}
      {notice ? <p className="pb-2 text-[11px] text-amber-300">{notice}</p> : null}

      {error ? (
        <div
          role="alert"
          className="mb-2 flex items-start justify-between gap-3 rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-200"
        >
          <div className="space-y-0.5">
            <p className="font-medium">
              {error.label}
              <span className="ml-2 text-[10px] text-rose-300/70">code: {error.code}</span>
            </p>
            <p className="text-[11px] text-rose-200/80">{error.message}</p>
            {error.retryable ? (
              <p className="text-[11px] text-rose-200/70">该错误可重试：点「重试上一条」。</p>
            ) : null}
          </div>
          <button
            type="button"
            onClick={() => clearError()}
            aria-label="关闭错误提示"
            className="rounded px-1.5 py-0.5 text-rose-200/70 transition hover:bg-rose-500/20 hover:text-rose-100"
          >
            ×
          </button>
        </div>
      ) : null}

      <form className="space-y-2 border-t border-night-700 pt-3" onSubmit={handleSubmit}>
        <textarea
          id="chat-input"
          name="message"
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={handleKeyDown}
          rows={2}
          placeholder="对澄音说点什么…（Enter 发送，Shift+Enter 换行）"
          className="w-full resize-none rounded-xl border border-night-700 bg-night-950/80 px-3 py-2 text-sm text-slate-100 placeholder:text-slate-600 focus:border-glow-400/70 focus:outline-none focus:ring-1 focus:ring-glow-400/40"
        />
        <div className="flex items-center justify-between gap-3">
          <p className="text-[11px] text-slate-600">
            {phase === "open" ? "连接正常" : `${PHASE_TEXT[phase]}；未连接时发送会给出可读错误`}
          </p>
          <div className="flex items-center gap-2">
            {canRetry ? (
              <button
                type="button"
                onClick={() => retryLastMessage()}
                className="rounded-full border border-night-700 px-4 py-1.5 text-xs text-slate-300 transition hover:border-glow-400/50 hover:text-glow-300"
              >
                重试上一条
              </button>
            ) : null}
            {streaming ? (
              <button
                type="button"
                onClick={() => cancelCurrentTurn()}
                className="rounded-full border border-rose-500/40 bg-rose-500/10 px-5 py-1.5 text-xs text-rose-200 transition hover:bg-rose-500/20"
              >
                停止
              </button>
            ) : null}
            <button
              type="submit"
              disabled={draft.trim().length === 0}
              className="rounded-full bg-glow-400/15 px-5 py-1.5 text-xs text-glow-300 ring-1 ring-inset ring-glow-400/40 transition hover:bg-glow-400/25 disabled:cursor-not-allowed disabled:opacity-40"
            >
              发送
            </button>
          </div>
        </div>
      </form>
    </main>
  );
}
