import { useEffect, useState, type FormEvent } from "react";

import { useWeatherStore } from "../../store/weatherStore";

function timeLabel(ms: number): string {
  try {
    return new Intl.DateTimeFormat("zh-CN", {
      hour: "2-digit",
      minute: "2-digit",
    }).format(new Date(ms));
  } catch {
    return "";
  }
}

/** 设置页「天气同步」：城市由 Open-Meteo 查询；没有城市时用 IP 粗定位。 */
export default function WeatherSection() {
  const weather = useWeatherStore((state) => state.weather);
  const loading = useWeatherStore((state) => state.loading);
  const error = useWeatherStore((state) => state.error);
  const [city, setCity] = useState("");

  useEffect(() => {
    if (weather?.city) {
      setCity(weather.city);
    }
  }, [weather?.city]);

  async function handleSubmit(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    await useWeatherStore.getState().setCity(city);
  }

  const temperature =
    weather !== null && weather.temperatureC !== null
      ? `${Math.round(weather.temperatureC)}°C`
      : null;

  return (
    <section className="mt-6 space-y-3 rounded-xl border border-night-700 bg-night-900/60 p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="text-sm text-slate-200">天气同步</h2>
          <p className="mt-1 text-[11px] leading-relaxed text-slate-500">
            用 Open-Meteo 查当前天气，每 15 分钟更新；填城市名，或点自动定位（IP
            粗定位，仅用于天气查询）。
          </p>
        </div>
        {weather ? (
          <div className="rounded-full border border-glow-400/25 bg-glow-400/[0.08] px-3 py-1.5 text-xs text-glow-300">
            {weather.label} · {temperature ?? "—"} · {weather.city}
          </div>
        ) : null}
      </div>

      <form className="flex flex-wrap items-center gap-2" onSubmit={handleSubmit}>
        <label htmlFor="settings-weather-city" className="sr-only">
          城市
        </label>
        <input
          id="settings-weather-city"
          name="weather_city"
          type="text"
          value={city}
          onChange={(event) => setCity(event.target.value)}
          placeholder="城市，例如 上海 / 武汉"
          maxLength={64}
          className="w-56 rounded-lg border border-white/10 bg-black/25 px-2.5 py-1.5 text-sm text-slate-100 placeholder:text-slate-500 focus:border-glow-400/60 focus:outline-none"
        />
        <button
          type="submit"
          disabled={loading}
          className="rounded-full border border-glow-400/40 px-4 py-1.5 text-xs text-glow-300 transition hover:bg-glow-400/10 disabled:opacity-50"
        >
          {loading ? "获取中…" : "应用城市"}
        </button>
        <button
          type="button"
          disabled={loading}
          onClick={() => void useWeatherStore.getState().locateMe()}
          className="rounded-full border border-white/10 px-4 py-1.5 text-xs text-slate-300 transition hover:border-glow-400/50 hover:text-glow-300 disabled:opacity-50"
        >
          自动定位
        </button>
      </form>

      {error ? (
        <p role="alert" className="text-[11px] text-rose-300">
          天气更新失败：{error}
        </p>
      ) : null}

      {weather ? (
        <p className="text-[11px] text-slate-500">
          数据：Open-Meteo（CC BY 4.0） · 更新于 {timeLabel(weather.fetchedAtMs)}
          {weather.locationSource === "ip" ? " · 自动定位（IP）" : ""}
        </p>
      ) : !loading ? (
        <p className="text-[11px] text-slate-500">尚未同步天气，填写城市或点自动定位。</p>
      ) : null}
    </section>
  );
}
