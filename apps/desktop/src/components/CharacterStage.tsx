/**
 * 澄音立绘层（聊天舞台，全屏页不显示）。
 *
 * - 运行时用 base.webp（由 See-through 的 23 层透明图 + 手工补回的鞋/发饰合成）；
 * - 水平锚在「扣掉右侧 380px 对话坞后的舞台中心」：left = 50% - 198px；
 * - 对话坞展开/收起时位置不跳（收起时只是露出更多房间）；
 * - pointer-events-none，不挡点击；后续待机动作会换成按 manifest 逐层绘制。
 */
export default function CharacterStage() {
  return (
    <div
      aria-hidden="true"
      data-character="chengyin"
      className="pointer-events-none absolute bottom-[18px] z-[1] hidden -translate-x-1/2 select-none lg:block"
      style={{ left: "calc(50% - 198px)", height: "clamp(360px, 68vh, 560px)" }}
    >
      {/* 脚底的一团柔影，让立绘落到地板上而不是浮着 */}
      <div className="absolute bottom-[2px] left-1/2 h-[24px] w-[58%] -translate-x-1/2 rounded-[50%] bg-black/40 blur-xl" />
      <img
        src="/character/chengyin/base.webp"
        alt=""
        draggable={false}
        className="relative h-full w-auto drop-shadow-[0_14px_24px_rgba(0,0,0,0.3)]"
      />
    </div>
  );
}
