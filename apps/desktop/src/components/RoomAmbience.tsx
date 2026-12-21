/**
 * 房间的只读环境层：只反映澄音自己的世界状态（目前是台灯）。
 *
 * 没有任何点击/悬停热点 —— 用户不能直接开关她的东西。光晕仅由服务端
 * `world.snapshot` / `action.start` 驱动的 worldStore 决定。
 */
import { useWorldStore } from "../store/worldStore";

export default function RoomAmbience() {
  const lampOn = useWorldStore((state) => state.lampOn);
  const actionSerial = useWorldStore((state) => state.actionSerial);

  return (
    <div
      aria-hidden="true"
      data-room-lamp={lampOn ? "on" : "off"}
      data-room-action={actionSerial}
      className={`pointer-events-none absolute inset-0 z-[2] transition-opacity duration-[1100ms] ease-out ${
        lampOn ? "opacity-100" : "opacity-0"
      }`}
      style={{
        mixBlendMode: "screen",
        background:
          "radial-gradient(ellipse 46% 58% at 37% 50%, rgba(255, 196, 112, 0.36) 0%, " +
          "rgba(255, 173, 88, 0.17) 42%, rgba(255, 160, 70, 0) 72%), " +
          "linear-gradient(180deg, rgba(255, 186, 104, 0.05), rgba(255, 167, 74, 0.1))",
      }}
    />
  );
}
