/** 设置页「当前生效配置」面板（T-S1 拆分），只读展示服务端快照。 */
import { contextWindowLabel, type SettingsSnapshot } from "../../settings/settings";

export interface ActiveSettingsProps {
  snapshot: SettingsSnapshot | null;
}

export default function ActiveSettings({ snapshot }: ActiveSettingsProps) {
  return (
    <section className="mt-6 space-y-1 rounded-xl border border-night-700 bg-night-900/40 p-4 text-xs text-slate-400">
      <p className="text-sm text-slate-300">当前生效配置（保存后立即更新，无需重启）</p>
      {snapshot ? (
        <>
          <p>
            base_url：
            <code className="text-slate-200">
              {snapshot.base_url.trim().length > 0 ? snapshot.base_url : "（未填写）"}
            </code>
          </p>
          <p>
            模型：
            <code className="text-slate-200">
              {snapshot.model.trim().length > 0 ? snapshot.model : "（未填写）"}
            </code>
          </p>
          <p>
            上下文窗口：
            <span className="text-slate-200">
              {contextWindowLabel(snapshot.context_window_tokens)} tokens（
              {snapshot.context_window_tokens}）
            </span>
          </p>
          <p>
            最近携带对话轮数：
            <span className="text-slate-200">{snapshot.recent_turns} 轮</span>
          </p>
          <p>
            主动消息：
            <span className="text-slate-200">
              {snapshot.proactive_enabled
                ? `开启 · 沉默 ${snapshot.proactive_idle_minutes} 分钟后 · 每日最多 ${snapshot.proactive_daily_limit} 次 · 最小间隔 ${snapshot.proactive_min_gap_minutes} 分钟 · 安静时段 ${snapshot.proactive_quiet_start}–${snapshot.proactive_quiet_end}`
                : `关闭（沉默关心；每日上限 ${snapshot.proactive_daily_limit} 次；安静时段 ${snapshot.proactive_quiet_start}–${snapshot.proactive_quiet_end}）`}
            </span>
          </p>
          <p>
            密钥：
            <span className="text-slate-200">
              {snapshot.has_api_key ? "已保存（不显示明文）" : "未设置（按无 key 请求）"}
            </span>
            <span className="ml-2 text-slate-500">
              {snapshot.tools_enabled ? "· 工具调用已开启" : "· 工具调用关闭"}
            </span>
          </p>
          <p>
            调试模式：
            <span className="text-slate-200">
              {snapshot.debug_enabled ? "开启（记录最近 20 轮，可在「调试」页查看）" : "关闭"}
            </span>
          </p>
          <p className="text-[10px] text-slate-600">读取自 core GET /settings</p>
        </>
      ) : (
        <p className="text-slate-500">尚未从 core 读取到设置。</p>
      )}
    </section>
  );
}
