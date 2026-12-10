/**
 * `scripts/gen-protocol-types.mjs` 的类型声明（该脚本是 .mjs，供 CLI 与 vitest 共用）。
 * 只声明导出，不参与构建产物。
 */

export interface GenerateOptions {
  schemaPath?: string;
  outputPath?: string;
}

export interface CheckResult {
  ok: boolean;
  outputPath: string;
  message: string;
  line: number | null;
}

export const SCRIPT_PATH: string;
export const SCRIPT_DIR: string;
export const APP_ROOT: string;
export const REPO_ROOT: string;
export const DEFAULT_SCHEMA_PATH: string;
export const DEFAULT_OUTPUT_PATH: string;

export function renderProtocolTypes(options?: GenerateOptions): Promise<string>;
export function writeProtocolTypes(
  options?: GenerateOptions,
): Promise<{ outputPath: string; content: string }>;
export function checkProtocolTypes(options?: GenerateOptions): Promise<CheckResult>;
