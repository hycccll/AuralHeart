/** 天气同步：core `/weather` 的响应类型、缓存（15 分钟）与本地存储。 */

import { coreBaseUrl } from "../api/client";

export type WeatherCondition =
  | "clear"
  | "partly_cloudy"
  | "overcast"
  | "fog"
  | "drizzle"
  | "rain"
  | "snow"
  | "thunder"
  | "unknown";

export interface WeatherObservation {
  city: string;
  region: string;
  country: string;
  latitude: number;
  longitude: number;
  locationSource: string;
  temperatureC: number | null;
  weatherCode: number;
  condition: WeatherCondition;
  label: string;
  isDay: boolean;
  cloudCover: number | null;
  precipitation: number | null;
  fetchedAt: string;
  source: string;
  /** 客户端写入的缓存时间戳（毫秒） */
  fetchedAtMs: number;
}

export interface WeatherLocation {
  city: string;
  region: string;
  country: string;
  latitude: number;
  longitude: number;
  locationSource: string;
}

export interface WeatherQuery {
  city?: string;
  latitude?: number;
  longitude?: number;
}

export const WEATHER_LOCATION_KEY = "auralheart.weather-location.v1";
export const WEATHER_CACHE_KEY = "auralheart.weather-cache.v1";
export const WEATHER_TTL_MS = 15 * 60 * 1000;
const CONDITIONS: WeatherCondition[] = [
  "clear",
  "partly_cloudy",
  "overcast",
  "fog",
  "drizzle",
  "rain",
  "snow",
  "thunder",
  "unknown",
];

function isCondition(value: unknown): value is WeatherCondition {
  return typeof value === "string" && (CONDITIONS as string[]).includes(value);
}

function defaultStorage(): Storage | null {
  try {
    return typeof localStorage === "undefined" ? null : localStorage;
  } catch {
    return null;
  }
}

export type WeatherStorage = Pick<Storage, "getItem" | "setItem" | "removeItem">;

export function isFreshWeather(weather: WeatherObservation | null, now = Date.now()): boolean {
  return weather !== null && now - weather.fetchedAtMs < WEATHER_TTL_MS;
}

export function toWeatherLocation(weather: WeatherObservation): WeatherLocation {
  return {
    city: weather.city,
    region: weather.region,
    country: weather.country,
    latitude: weather.latitude,
    longitude: weather.longitude,
    locationSource: weather.locationSource,
  };
}

function isWeatherResponse(value: unknown): value is Omit<WeatherObservation, "fetchedAtMs"> {
  if (typeof value !== "object" || value === null) {
    return false;
  }
  const v = value as Record<string, unknown>;
  return (
    typeof v.city === "string" &&
    typeof v.label === "string" &&
    isCondition(v.condition) &&
    typeof v.latitude === "number" &&
    typeof v.longitude === "number" &&
    typeof v.fetchedAt === "string"
  );
}

/** 请求本机 core 的 `/weather`；有坐标时直接查，有城市时给城市，都没有则后端 IP 粗定位。 */
export async function fetchWeatherFromCore(
  query: WeatherQuery = {},
  options: { baseUrl?: string; fetchImpl?: typeof fetch } = {},
): Promise<WeatherObservation> {
  const { baseUrl = coreBaseUrl(), fetchImpl = fetch } = options;
  const params = new URLSearchParams();
  if (query.city) {
    params.set("city", query.city);
  }
  if (typeof query.latitude === "number" && typeof query.longitude === "number") {
    params.set("latitude", String(query.latitude));
    params.set("longitude", String(query.longitude));
  }
  const queryString = params.toString();
  const response = await fetchImpl(
    `${baseUrl.replace(/\/+$/, "")}/weather${queryString ? `?${queryString}` : ""}`,
    { headers: { Accept: "application/json" } },
  );
  if (!response.ok) {
    let message = `GET /weather 返回 ${response.status}`;
    try {
      const body = (await response.json()) as { message?: unknown };
      if (typeof body.message === "string" && body.message.length > 0) {
        message = body.message;
      }
    } catch {
      // 用状态码兜底。
    }
    throw new Error(message);
  }
  const body: unknown = await response.json();
  if (!isWeatherResponse(body)) {
    throw new Error("天气接口返回格式不正确");
  }
  return { ...body, fetchedAtMs: Date.now() };
}

export function readWeatherCache(
  storage: WeatherStorage | null = defaultStorage(),
): WeatherObservation | null {
  if (storage === null) {
    return null;
  }
  try {
    const raw = storage.getItem(WEATHER_CACHE_KEY);
    if (raw === null) {
      return null;
    }
    const parsed: unknown = JSON.parse(raw);
    return isWeatherResponse(parsed) ? (parsed as WeatherObservation) : null;
  } catch {
    return null;
  }
}

export function readWeatherLocation(
  storage: WeatherStorage | null = defaultStorage(),
): WeatherLocation | null {
  if (storage === null) {
    return null;
  }
  try {
    const raw = storage.getItem(WEATHER_LOCATION_KEY);
    if (raw === null) {
      return null;
    }
    const parsed = JSON.parse(raw) as Partial<WeatherLocation>;
    if (
      typeof parsed.city === "string" &&
      typeof parsed.latitude === "number" &&
      typeof parsed.longitude === "number"
    ) {
      return {
        city: parsed.city,
        region: typeof parsed.region === "string" ? parsed.region : "",
        country: typeof parsed.country === "string" ? parsed.country : "",
        latitude: parsed.latitude,
        longitude: parsed.longitude,
        locationSource: typeof parsed.locationSource === "string" ? parsed.locationSource : "city",
      };
    }
    return null;
  } catch {
    return null;
  }
}

export function writeWeatherStorage(
  weather: WeatherObservation,
  storage: WeatherStorage | null = defaultStorage(),
): void {
  if (storage === null) {
    return;
  }
  try {
    storage.setItem(WEATHER_CACHE_KEY, JSON.stringify(weather));
    storage.setItem(WEATHER_LOCATION_KEY, JSON.stringify(toWeatherLocation(weather)));
  } catch {
    // localStorage 满/禁用不应影响当前天气展示。
  }
}

export function clearWeatherStorage(storage: WeatherStorage | null = defaultStorage()): void {
  if (storage === null) {
    return;
  }
  try {
    storage.removeItem(WEATHER_CACHE_KEY);
    storage.removeItem(WEATHER_LOCATION_KEY);
  } catch {
    // ignore
  }
}
