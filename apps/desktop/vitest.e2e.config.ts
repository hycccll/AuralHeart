import { defineConfig } from "vitest/config";

/**
 * T1-4 端到端专用 vitest 配置：只跑 `e2e/**\/*.e2e.ts`，需要外部已启动真实
 * WS 服务（由 scripts/e2e-chat.ps1 负责起停），因此**不**并入门禁默认的
 * `npm test`（默认 include 只匹配 `*.test.ts`）。
 */
export default defineConfig({
  test: {
    environment: "node",
    include: ["e2e/**/*.e2e.ts"],
    testTimeout: 20_000,
    hookTimeout: 10_000,
    reporters: ["verbose"],
    // 端到端要逐帧打印 type/traceId，禁用 vitest 的控制台拦截。
    disableConsoleIntercept: true,
  },
});
