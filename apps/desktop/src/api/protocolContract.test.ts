import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { describe, expect, it } from "vitest";

import {
  checkProtocolTypes,
  renderProtocolTypes,
  DEFAULT_OUTPUT_PATH,
  DEFAULT_SCHEMA_PATH,
  SCRIPT_PATH,
} from "../../scripts/gen-protocol-types.mjs";

import {
  CLIENT_TO_SERVER_TYPES,
  MESSAGE_TYPES,
  PROTOCOL_MESSAGES,
  PROTOCOL_VERSION,
  SERVER_TO_CLIENT_TYPES,
} from "./protocol";

interface ProtocolSchemaTypeGroups {
  clientToServer: string[];
  serverToClient: string[];
  all: string[];
}

interface ProtocolSchemaShape {
  "x-protocol-version": string;
  "x-message-types": ProtocolSchemaTypeGroups;
}

const schema = JSON.parse(readFileSync(DEFAULT_SCHEMA_PATH, "utf8")) as ProtocolSchemaShape;

function sha256(text: string): string {
  return createHash("sha256").update(text, "utf8").digest("hex");
}

/**
 * 生成物与 protocol/schema.json 的契约测试：
 * 1) 生成器确定性（同一 schema 两次渲染字节一致，sha256 相同）；
 * 2) 仓库内产物不过期（真实跑 CLI --check，退出码 0）；
 * 3) 产物过期时校验失败（非零退出的判定逻辑）；
 * 4) 消息 type 清单、方向、版本与 schema 完全一致。
 */
describe("protocolTypes 生成物契约", () => {
  it("同一 schema 两次渲染字节一致（sha256 相同）", async () => {
    const first = await renderProtocolTypes();
    const second = await renderProtocolTypes();
    expect(sha256(first)).toBe(sha256(second));
    expect(first).toContain('export const PROTOCOL_VERSION = "1.0.0-p0" as const;');
  });

  it("仓库产物与 schema 一致：CLI --check 退出码为 0", () => {
    const result = spawnSync(process.execPath, [SCRIPT_PATH, "--check"], {
      cwd: process.cwd(),
      encoding: "utf8",
    });
    expect(result.status, result.stderr).toBe(0);
    expect(result.stdout).toContain("一致");
  });

  it("产物过期时 --check 判定失败并给出行号", async () => {
    const directory = mkdtempSync(join(tmpdir(), "auralheart-protocol-"));
    try {
      const staleOutput = join(directory, "protocolTypes.ts");
      writeFileSync(staleOutput, "// 过期的产物\n", "utf8");
      const check = await checkProtocolTypes({ outputPath: staleOutput });
      expect(check.ok).toBe(false);
      expect(check.line).toBe(1);
      expect(check.message).toContain("不一致");
    } finally {
      rmSync(directory, { recursive: true, force: true });
    }
  });

  it("产物文件存在并带生成器标记（防止手改）", () => {
    expect(existsSync(DEFAULT_OUTPUT_PATH)).toBe(true);
    const content = readFileSync(DEFAULT_OUTPUT_PATH, "utf8");
    expect(content.startsWith("/**")).toBe(true);
    expect(content).toContain("gen-protocol-types.mjs");
    expect(content).toContain("请勿手改");
    expect(content).toContain("PROTOCOL_MESSAGES");
  });

  it("消息 type 清单、方向与 schema 完全一致", () => {
    expect([...MESSAGE_TYPES].sort()).toEqual([...schema["x-message-types"].all].sort());
    expect([...CLIENT_TO_SERVER_TYPES].sort()).toEqual(
      [...schema["x-message-types"].clientToServer].sort(),
    );
    expect([...SERVER_TO_CLIENT_TYPES].sort()).toEqual(
      [...schema["x-message-types"].serverToClient].sort(),
    );
    expect(PROTOCOL_MESSAGES.map((spec) => spec.type).sort()).toEqual(
      [...schema["x-message-types"].all].sort(),
    );
    expect(PROTOCOL_VERSION).toBe(schema["x-protocol-version"]);
  });

  it("每条消息都有可执行校验描述（载荷引用已生成定义）", () => {
    expect(PROTOCOL_MESSAGES).toHaveLength(MESSAGE_TYPES.length);
    for (const spec of PROTOCOL_MESSAGES) {
      expect(spec.direction, spec.type).toMatch(/^(clientToServer|serverToClient)$/);
      expect(spec.payload.kind, spec.type).toBe("ref");
      expect(spec.envelopeKeys.length, spec.type).toBeGreaterThan(0);
      expect(spec.envelopeRequired, spec.type).toContain("payload");
      expect(spec.envelopeRequired, spec.type).toContain("type");
    }
  });
});
