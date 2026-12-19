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
        className={`max-w-[86%] rounded-2xl px-4 py-2.5 text-[13.5px] leading-relaxed backdrop-blur-sm ${
          isUser
            ? "rounded-br-md border border-glow-400/25 bg-glow-400/[0.16] text-[#fff3dd]"
            : "rounded-bl-md border border-white/[0.07] bg-white/[0.045] text-[#e9e3d7]"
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
                    className="rounded-lg border border-white/[0.08] bg-black/20 px-2 py-1.5"
                  >
                    <div className="text-glow-300">{name}</div>
                    <pre className="mt-1 whitespace-pre-wrap break-words font-sans text-slate-400">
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
export default function ChatView({
  timeLabel = "雨夜",
  weatherSummary = null,
}: {
  timeLabel?: string;
  weatherSummary?: string | null;
}) {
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
  const [dockCollapsed, setDockCollapsed] = useState(false);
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
  }, [messages, streaming, dockCollapsed]);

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

  if (dockCollapsed) {
    return (
      <main className="flex h-full w-full items-end justify-end p-4 lg:p-5">
        <button
          type="button"
          onClick={() => setDockCollapsed(false)}
          aria-label="展开对话"
          className="glass-panel flex items-center gap-3 rounded-full py-2.5 pl-2.5 pr-4 text-sm text-[#f4ead8] transition hover:brightness-110"
        >
          <span className="flex h-9 w-9 items-center justify-center rounded-full border border-glow-400/30 bg-glow-400/10 font-serif text-base text-glow-300">
            澄
          </span>
          <span className="text-left">
            <span className="block text-[12px] tracking-[0.18em]">展开对话</span>
            <span className="block text-[10px] text-slate-400">
              {streaming ? "正在回复…" : `${PHASE_TEXT[phase]} · ${MOOD_LABELS[mood]}`}
            </span>
          </span>
        </button>
      </main>
    );
  }

  return (
    <main className="flex h-full min-h-0 w-full gap-4 px-3 py-3 lg:justify-end lg:gap-4 lg:px-4 lg:py-4">
      <div className="hidden min-h-0 min-w-0 flex-1 flex-col justify-between lg:flex">
        <div className="flex items-center gap-2 self-start rounded-full border border-white/10 bg-[#06101e]/45 px-3 py-1.5 text-[11px] tracking-wide text-slate-300 backdrop-blur-md">
          <span className="h-1.5 w-1.5 rounded-full bg-glow-400" />
          书房
          <span className="text-slate-500">·</span>
          {timeLabel}
          {weatherSummary ? (
            <>
              <span className="text-slate-500">·</span>
              {weatherSummary}
            </>
          ) : null}
        </div>
        <p className="text-[10px] tracking-[0.22em] text-slate-500/80">AURALHEART · STUDY</p>
      </div>

      <section
        aria-label="对话"
        className="glass-panel relative flex h-full min-h-0 w-full max-w-[560px] flex-col overflow-hidden rounded-[28px] lg:h-[620px] lg:max-h-full lg:w-[380px] lg:shrink-0 lg:self-center lg:rounded-[36px]"
      >
        <header className="flex flex-wrap items-center justify-between gap-2 border-b border-white/[0.07] px-5 py-4">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-full border border-glow-400/30 bg-glow-400/10 font-serif text-lg text-glow-300">
              澄
            </div>
            <div>
              <h1 className="font-serif text-xl leading-none tracking-[0.2em] text-[#f4ead8]">
                澄音
              </h1>
              <p className="mt-1.5 flex items-center gap-1.5 text-[11px] text-slate-400">
                <span
                  className={`h-1.5 w-1.5 rounded-full ${
                    phase === "open" ? "bg-emerald-300" : "bg-amber-300"
                  }`}
                />
                {PHASE_TEXT[phase]} · {MOOD_LABELS[mood]}
              </p>
            </div>
          </div>
          <div className="flex items-center gap-2 text-[11px] text-slate-500">
            {phase === "reconnecting" ? <span>连接断开，正在自动重连…</span> : null}
            {phase === "closed" || phase === "idle" ? (
              <button
                type="button"
                onClick={() => connectChat()}
                className="rounded-full border border-white/10 px-2.5 py-1 text-[11px] text-slate-300 transition hover:border-glow-400/50 hover:text-glow-300"
              >
                重新连接
              </button>
            ) : null}
            <button
              type="button"
              onClick={() => setDockCollapsed(true)}
              aria-label="收起对话坞"
              title="收起对话，看看房间"
              className="rounded-full border border-white/10 px-2.5 py-1 text-[11px] text-slate-400 transition hover:border-glow-400/40 hover:text-glow-300"
            >
              收起
            </button>
          </div>
        </header>

        <div
          ref={listRef}
          className="min-h-0 flex-1 space-y-3 overflow-y-auto px-5 py-4"
          role="log"
          aria-label="对话记录"
          aria-live="polite"
        >
          {messages.length === 0 && historyLoading === "initial" ? (
            <p className="py-12 text-center text-sm text-slate-400">正在读取历史记录…</p>
          ) : messages.length === 0 && historyError ? (
            <div className="mx-auto max-w-md space-y-2 py-12 text-center text-sm text-slate-400">
              <p role="alert" className="text-amber-300">
                历史记录加载失败：{historyError}
              </p>
              <button
                type="button"
                onClick={() => void loadInitialHistory()}
                className="rounded-full border border-white/10 px-3 py-1 text-xs text-slate-300 transition hover:border-glow-400/50 hover:text-glow-300"
              >
                重试加载历史
              </button>
            </div>
          ) : messages.length === 0 ? (
            <div className="mx-auto max-w-md space-y-2 py-12 text-center text-sm text-slate-400">
              <p className="font-serif text-base text-[#e9dcc4]">
                她还没完全醒来，但已经在听你说话了。
              </p>
              <p className={settingsState === "missing" ? "text-amber-300/80" : "text-slate-500"}>
                {chatEmptyText(settingsState)}
              </p>
              {settingsState === "missing" ? (
                <p className="text-[11px] text-slate-500">
                  打开左侧「设置」，填写 base_url 与模型名并保存即可。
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
                        className="rounded-full border border-white/10 px-2.5 py-0.5 text-slate-300 transition hover:border-glow-400/50 hover:text-glow-300"
                      >
                        重试
                      </button>
                    </>
                  ) : null}
                  {historyHasMore && historyLoading === null && historyError === null ? (
                    <button
                      type="button"
                      onClick={handleLoadEarlier}
                      className="rounded-full border border-white/10 bg-white/[0.035] px-3 py-1 text-slate-300 transition hover:border-glow-400/40 hover:text-glow-300"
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

        <div className="border-t border-white/[0.07] px-4 pb-3 pt-2.5">
          {streaming && !hasStreamingBubble ? (
            <p className="pb-1 text-[11px] text-slate-400">对方正在输入…</p>
          ) : null}
          {toolLine ? <p className="pb-1 text-[11px] text-glow-300">{toolLine}</p> : null}
          {notice ? <p className="pb-2 text-[11px] text-amber-300">{notice}</p> : null}

          {error ? (
            <div
              role="alert"
              className="mb-2 flex items-start justify-between gap-3 rounded-xl border border-rose-400/30 bg-rose-500/10 px-3 py-2 text-xs text-rose-200"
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

          <form className="space-y-2" onSubmit={handleSubmit}>
            <textarea
              id="chat-input"
              name="message"
              value={draft}
              onChange={(event) => setDraft(event.target.value)}
              onKeyDown={handleKeyDown}
              rows={2}
              placeholder="想跟澄音说什么…（Enter 发送，Shift+Enter 换行）"
              className="w-full resize-none rounded-2xl border border-white/10 bg-black/25 px-3.5 py-2.5 text-sm text-[#f0eadf] placeholder:text-slate-500 focus:border-glow-400/60 focus:outline-none focus:ring-2 focus:ring-glow-400/15"
            />
            <div className="flex items-center justify-between gap-3">
              <p className="text-[10px] text-slate-500">
                {phase === "open"
                  ? "Enter 发送 · Shift+Enter 换行"
                  : `${PHASE_TEXT[phase]}；未连接时发送会给出可读错误`}
              </p>
              <div className="flex items-center gap-2">
                {canRetry ? (
                  <button
                    type="button"
                    onClick={() => retryLastMessage()}
                    className="rounded-full border border-white/10 px-4 py-1.5 text-xs text-slate-300 transition hover:border-glow-400/50 hover:text-glow-300"
                  >
                    重试上一条
                  </button>
                ) : null}
                {streaming ? (
                  <button
                    type="button"
                    onClick={() => cancelCurrentTurn()}
                    className="rounded-full border border-rose-400/30 bg-rose-400/10 px-4 py-1.5 text-xs text-rose-200 transition hover:bg-rose-400/20"
                  >
                    停止
                  </button>
                ) : null}
                <button
                  type="submit"
                  disabled={draft.trim().length === 0}
                  className="rounded-full bg-glow-400 px-5 py-1.5 text-xs font-medium text-[#1a1308] transition hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-40"
                >
                  发送
                </button>
              </div>
            </div>
          </form>
        </div>
      </section>
    </main>
  );
}
