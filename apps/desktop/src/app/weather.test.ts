import { describe, expect, it } from "vitest";

import {
  WEATHER_CACHE_KEY,
  WEATHER_LOCATION_KEY,
  WEATHER_TTL_MS,
  fetchWeatherFromCore,
  isFreshWeather,
  readWeatherCache,
  readWeatherLocation,
  writeWeatherStorage,
  type WeatherObservation,
} from "./weather";

class MemoryStorage {
  private values = new Map<string, string>();

  getItem(key: string): string | null {
    return this.values.get(key) ?? null;
  }

  setItem(key: string, value: string): void {
    this.values.set(key, value);
  }

  removeItem(key: string): void {
    this.values.delete(key);
  }
}

function sample(overrides: Partial<WeatherObservation> = {}): WeatherObservation {
  return {
    city: "武汉",
    region: "湖北",
    country: "中国",
    latitude: 30.58333,
    longitude: 114.26667,
    locationSource: "ip",
    temperatureC: 2.2,
    weatherCode: 51,
    condition: "drizzle",
    label: "毛毛雨",
    isDay: false,
    cloudCover: 100,
    precipitation: 0.03,
    fetchedAt: "2026-12-20T05:15:00+00:00",
    source: "open-meteo",
    fetchedAtMs: 1000,
    ...overrides,
  };
}

describe("weather cache", () => {
  it("checks the 15 minute TTL", () => {
    const item = sample({ fetchedAtMs: 10_000 });
    expect(isFreshWeather(item, 10_000 + WEATHER_TTL_MS - 1)).toBe(true);
    expect(isFreshWeather(item, 10_000 + WEATHER_TTL_MS)).toBe(false);
    expect(isFreshWeather(null, 10_000)).toBe(false);
  });

  it("writes/reads observation and derived location", () => {
    const storage = new MemoryStorage();
    const item = sample();
    writeWeatherStorage(item, storage);
    expect(storage.getItem(WEATHER_CACHE_KEY)).toContain("毛毛雨");
    expect(readWeatherCache(storage)).toMatchObject({ city: "武汉", condition: "drizzle" });
    expect(readWeatherLocation(storage)).toMatchObject({
      city: "武汉",
      latitude: 30.58333,
      locationSource: "ip",
    });
    expect(storage.getItem(WEATHER_LOCATION_KEY)).toContain("武汉");
  });

  it("ignores corrupt cache", () => {
    const storage = new MemoryStorage();
    storage.setItem(WEATHER_CACHE_KEY, "{bad json");
    expect(readWeatherCache(storage)).toBeNull();
    storage.setItem(WEATHER_CACHE_KEY, JSON.stringify({ city: "武汉" }));
    expect(readWeatherCache(storage)).toBeNull();
    expect(readWeatherLocation({} as never)).toBeNull();
  });
});

describe("fetchWeatherFromCore", () => {
  it("passes city or coordinates to core /weather", async () => {
    const calls: string[] = [];
    const payload = sample({ fetchedAtMs: 0 });
    const fetchImpl = (async (input: string | URL | Request) => {
      calls.push(String(input));
      return {
        ok: true,
        status: 200,
        json: async () => payload,
      } as Response;
    }) as typeof fetch;

    const byCity = await fetchWeatherFromCore(
      { city: "上海" },
      { baseUrl: "http://127.0.0.1:8787", fetchImpl },
    );
    expect(calls[0]).toContain("/weather?city=");
    expect(calls[0]).toContain("%E4%B8%8A%E6%B5%B7");
    expect(byCity.fetchedAtMs).toBeGreaterThan(0);

    await fetchWeatherFromCore(
      { latitude: 31.22, longitude: 121.46 },
      { baseUrl: "http://127.0.0.1:8787", fetchImpl },
    );
    expect(calls[1]).toContain("latitude=31.22");
    expect(calls[1]).toContain("longitude=121.46");
  });

  it("throws the API message for a 404", async () => {
    const fetchImpl = (async () =>
      ({
        ok: false,
        status: 404,
        json: async () => ({ message: "找不到这个城市" }),
      }) as Response) as typeof fetch;
    await expect(fetchWeatherFromCore({ city: "x" }, { fetchImpl })).rejects.toThrow(
      "找不到这个城市",
    );
  });
});
