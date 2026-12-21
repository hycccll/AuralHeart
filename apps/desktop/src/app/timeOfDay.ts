/** 现实时间 → 背景时段。四档按本地时区的小时数切换，纯前端展示。 */
import { useEffect, useState } from "react";

export type TimeOfDay = "dawn" | "day" | "dusk" | "night";

export interface TimeBand {
  id: TimeOfDay;
  label: string;
  /** 书桌摇臂台灯亮着的版本（原画） */
  image: string;
  /** 同一房间、书桌台灯关掉的版本：灯罩熄、桌面/音箱/抽屉受光减弱；其它灯不变 */
  lampOffImage: string;
}

export const TIME_BANDS: TimeBand[] = [
  {
    id: "dawn",
    label: "清晨",
    image: "/backgrounds/dawn.webp",
    lampOffImage: "/backgrounds/dawn-lamp-off.webp",
  },
  {
    id: "day",
    label: "白昼",
    image: "/backgrounds/day.webp",
    lampOffImage: "/backgrounds/day-lamp-off.webp",
  },
  {
    id: "dusk",
    label: "黄昏",
    image: "/backgrounds/dusk.webp",
    lampOffImage: "/backgrounds/dusk-lamp-off.webp",
  },
  {
    id: "night",
    label: "雨夜",
    image: "/backgrounds/night.webp",
    lampOffImage: "/backgrounds/night-lamp-off.webp",
  },
];

export const TIME_PREVIEW_STORAGE_KEY = "auralheart.time-preview.v1";
export const TIME_PREVIEW_EVENT = "auralheart-time-preview";

export function isTimeOfDay(value: unknown): value is TimeOfDay {
  return value === "dawn" || value === "day" || value === "dusk" || value === "night";
}

/** 05–07 清晨、08–16 白昼、17–19 黄昏、其余雨夜。 */
export function timeOfDayForHour(hour: number): TimeOfDay {
  const h = Math.floor(hour);
  if (h >= 5 && h < 8) return "dawn";
  if (h >= 8 && h < 17) return "day";
  if (h >= 17 && h < 20) return "dusk";
  return "night";
}

export function currentTimeOfDay(now: Date = new Date()): TimeOfDay {
  return timeOfDayForHour(now.getHours());
}

export function timeBandFor(id: TimeOfDay): TimeBand {
  return TIME_BANDS.find((band) => band.id === id) ?? TIME_BANDS[TIME_BANDS.length - 1];
}

/** 灯亮用原画，灯关用同构图的 lamp-off 版本。 */
export function timeBandImage(band: TimeBand, lampOn: boolean): string {
  return lampOn ? band.image : band.lampOffImage;
}

function defaultStorage(): Storage | null {
  try {
    return typeof localStorage === "undefined" ? null : localStorage;
  } catch {
    return null;
  }
}

export function readTimePreview(storage: Pick<Storage, "getItem"> | null): TimeOfDay | null {
  if (storage === null) {
    return null;
  }
  try {
    const value = storage.getItem(TIME_PREVIEW_STORAGE_KEY);
    return isTimeOfDay(value) ? value : null;
  } catch {
    return null;
  }
}

/** 调试预览：传 null 恢复跟随现实时间。会通知本窗口的 useTimeOfDay 立即刷新。 */
export function setTimePreview(value: TimeOfDay | null): void {
  try {
    const storage = defaultStorage();
    if (value === null) {
      storage?.removeItem(TIME_PREVIEW_STORAGE_KEY);
    } else {
      storage?.setItem(TIME_PREVIEW_STORAGE_KEY, value);
    }
  } catch {
    // 只是调试预览；无 localStorage 时忽略。
  }
  try {
    window.dispatchEvent(new Event(TIME_PREVIEW_EVENT));
  } catch {
    // 非浏览器环境无 window。
  }
}

function resolveTimeOfDay(): TimeOfDay {
  return readTimePreview(defaultStorage()) ?? currentTimeOfDay();
}

export interface TimeOfDayState {
  id: TimeOfDay;
  label: string;
  /** 是否正在调试预览（不随现实时间） */
  preview: boolean;
}

/** App 级 hook：实时时间里每 30 秒检查一次，也监听调试预览切换。 */
export function useTimeOfDay(): TimeOfDayState {
  const [id, setId] = useState<TimeOfDay>(() => resolveTimeOfDay());
  const [preview, setPreview] = useState<boolean>(() => readTimePreview(defaultStorage()) !== null);

  useEffect(() => {
    const refresh = (): void => {
      const next = resolveTimeOfDay();
      const nextPreview = readTimePreview(defaultStorage()) !== null;
      setId(next);
      setPreview(nextPreview);
    };
    refresh();
    const timer = window.setInterval(refresh, 30_000);
    window.addEventListener(TIME_PREVIEW_EVENT, refresh);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener(TIME_PREVIEW_EVENT, refresh);
    };
  }, []);

  return { id, label: timeBandFor(id).label, preview };
}
