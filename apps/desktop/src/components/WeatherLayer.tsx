import type { WeatherCondition } from "../app/weather";

/**
 * 当前天气的轻量视觉反馈（不换底图、不再调 API）：
 * 雨/毛毛雨 => 斜向雨丝；雷暴 => 雨丝 + 偶发闪光；雪 => 两层落雪；阴/雾 => 低对比冷色罩。
 */
export default function WeatherLayer({ condition }: { condition: WeatherCondition | null }) {
  if (
    condition === null ||
    condition === "clear" ||
    condition === "partly_cloudy" ||
    condition === "unknown"
  ) {
    return null;
  }
  const classes: string[] = [];
  if (condition === "rain" || condition === "thunder") {
    classes.push("weather-rain");
  }
  if (condition === "drizzle") {
    classes.push("weather-rain", "weather-drizzle");
  }
  if (condition === "thunder") {
    classes.push("weather-thunder");
  }
  if (condition === "snow") {
    classes.push("weather-snow");
  }
  if (condition === "overcast") {
    classes.push("weather-cloudy");
  }
  if (condition === "fog") {
    classes.push("weather-fog");
  }
  return (
    <div
      aria-hidden="true"
      data-weather={condition}
      className={`weather-layer pointer-events-none absolute inset-0 overflow-hidden ${classes.join(" ")}`}
    />
  );
}
