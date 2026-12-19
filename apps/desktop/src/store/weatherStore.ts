import { create } from "zustand";

import {
  fetchWeatherFromCore,
  isFreshWeather,
  readWeatherCache,
  readWeatherLocation,
  writeWeatherStorage,
  type WeatherObservation,
  type WeatherQuery,
} from "../app/weather";

interface WeatherDataState {
  weather: WeatherObservation | null;
  loading: boolean;
  error: string | null;
  initialized: boolean;
}

interface WeatherActions {
  /** 读本地缓存，必要时后台刷新；App 启动调用一次。 */
  init(): void;
  refresh(force?: boolean): Promise<void>;
  setCity(city: string): Promise<boolean>;
  locateMe(): Promise<void>;
}

export type WeatherState = WeatherDataState & WeatherActions;

function errorText(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

function refreshQuery(weather: WeatherObservation | null): WeatherQuery {
  if (weather !== null) {
    return { city: weather.city, latitude: weather.latitude, longitude: weather.longitude };
  }
  const location = readWeatherLocation();
  return location === null
    ? {}
    : { city: location.city, latitude: location.latitude, longitude: location.longitude };
}

export const useWeatherStore = create<WeatherState>()((set, get) => ({
  weather: null,
  loading: false,
  error: null,
  initialized: false,

  init: () => {
    if (get().initialized) {
      return;
    }
    const cached = readWeatherCache();
    set({ weather: cached, initialized: true });
    void get().refresh(false);
  },

  refresh: async (force = false) => {
    const state = get();
    if (state.loading) {
      return;
    }
    if (!force && isFreshWeather(state.weather)) {
      return;
    }
    set({ loading: true, error: null });
    try {
      const weather = await fetchWeatherFromCore(refreshQuery(state.weather));
      writeWeatherStorage(weather);
      set({ weather, loading: false, error: null });
    } catch (error) {
      set({ loading: false, error: errorText(error) });
    }
  },

  setCity: async (city) => {
    const trimmed = city.trim();
    if (trimmed.length === 0) {
      set({ error: "请填写城市名" });
      return false;
    }
    set({ loading: true, error: null });
    try {
      const weather = await fetchWeatherFromCore({ city: trimmed });
      writeWeatherStorage(weather);
      set({ weather, loading: false, error: null });
      return true;
    } catch (error) {
      set({ loading: false, error: errorText(error) });
      return false;
    }
  },

  locateMe: async () => {
    set({ loading: true, error: null });
    try {
      const weather = await fetchWeatherFromCore({});
      writeWeatherStorage(weather);
      set({ weather, loading: false, error: null });
    } catch (error) {
      set({ loading: false, error: errorText(error) });
    }
  },
}));
