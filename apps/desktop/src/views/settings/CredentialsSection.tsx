/** 设置页「凭据 / 工具调用」区块（T-S1 拆分）：API Key 只写不读 + 工具开关。 */
import { INPUT_CLASS } from "./formStyles";

export interface CredentialsSectionProps {
  apiKey: string;
  apiKeyPlaceholder: string;
  hasApiKey: boolean;
  toolsEnabled: boolean;
  busy: boolean;
  onApiKeyChange: (value: string) => void;
  onToolsEnabledChange: (checked: boolean) => void;
}

export default function CredentialsSection({
  apiKey,
  apiKeyPlaceholder,
  hasApiKey,
  toolsEnabled,
  busy,
  onApiKeyChange,
  onToolsEnabledChange,
}: CredentialsSectionProps) {
  return (
    <>
      {/* 3. api_key：只写不读，留空不修改 */}
      <div className="space-y-1.5">
        <label htmlFor="settings-api-key" className="block text-sm text-slate-300">
          API Key
        </label>
        <input
          id="settings-api-key"
          name="api_key"
          type="password"
          className={INPUT_CLASS}
          placeholder={apiKeyPlaceholder}
          value={apiKey}
          onChange={(event) => onApiKeyChange(event.target.value)}
          autoComplete="off"
          spellCheck={false}
          disabled={busy}
        />
        <p className="text-[11px] text-slate-500">
          输入框固定为密码类型；
          <span className="text-slate-400">
            {hasApiKey
              ? "服务端已保存密钥，输入框不回显；留空保存表示不修改。"
              : "留空允许保存，本地端点通常不需要密钥（请求不带 Authorization）。"}
          </span>
        </p>
      </div>

      {/* 4. 工具调用 */}
      <div className="flex items-start gap-3 rounded-xl border border-night-700 bg-night-900/60 p-4">
        <input
          id="settings-tool-calling"
          name="tools_enabled"
          type="checkbox"
          checked={toolsEnabled}
          onChange={(event) => onToolsEnabledChange(event.target.checked)}
          disabled={busy}
          className="mt-0.5 h-4 w-4 rounded border-night-700 bg-night-950 text-glow-400 accent-glow-400 disabled:opacity-50"
        />
        <label htmlFor="settings-tool-calling" className="space-y-0.5 text-sm text-slate-300">
          <span className="block">允许模型调用工具</span>
          <span className="block text-[11px] text-slate-500">
            开启后模型可触发 memory.search 等工具；P0 默认关闭。
          </span>
        </label>
      </div>
    </>
  );
}
