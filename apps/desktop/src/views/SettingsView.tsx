/** 设置页入口（F1 + T7-2b；T-S1 把表单拆到 ./settings/SettingsForm）。 */
import { settingsRepository, type SettingsRepository } from "../settings/settings";

import SettingsForm from "./settings/SettingsForm";
import WeatherSection from "./settings/WeatherSection";

export interface SettingsViewProps {
  /** 测试/后续替换实现；默认走 core 的 GET/PATCH /settings。 */
  repository?: SettingsRepository;
}

/**
 * 设置页。
 *
 * 读写都走 core 的 HTTP 接口：打开时 `GET /settings`，保存时 `PATCH /settings`。
 * 字段顺序按产品口径：base_url（首位、醒目）→ model → api_key → 工具调用开关。
 * api_key 只写不读：GET 只回 `has_api_key`，输入框永远不回显明文，留空保存表示
 * 不修改原密钥。
 */
export default function SettingsView({ repository = settingsRepository }: SettingsViewProps) {
  return (
    <main className="mx-auto h-full w-full max-w-2xl overflow-y-auto px-6 py-6">
      <header className="mb-6 space-y-1">
        <h1 className="text-2xl font-light tracking-[0.16em] text-glow-300">设置</h1>
        <p className="text-xs text-slate-500">
          接入你自己的 OpenAI 兼容模型服务。配置保存在 core 的本地数据库（
          <code className="rounded bg-night-800 px-1">GET/PATCH /settings</code>
          ），密钥只写不读，界面不显示明文。
        </p>
      </header>

      <SettingsForm repository={repository} />
      <WeatherSection />
    </main>
  );
}
