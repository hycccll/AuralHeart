#!/usr/bin/env node
/**
 * 由 protocol/schema.json 生成 src/api/protocolTypes.ts。
 *
 * 用法（在 apps/desktop 下）：
 *   node scripts/gen-protocol-types.mjs           # 生成/覆盖产物
 *   node scripts/gen-protocol-types.mjs --check   # 只校验产物是否最新（不一致非零退出，CI 用）
 *
 * 约束：
 *   - 只读 protocol/schema.json，不修改 schema；
 *   - 同一份 schema 连续生成两次，产物字节完全一致（UTF-8 + LF，统一经 prettier 格式化）；
 *   - 遇到生成器未实现的 JSON Schema 关键字直接报错退出，避免静默生成错误类型。
 */
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import prettier from "prettier";

/** 当前脚本路径（供测试直接定位 CLI）。 */
export const SCRIPT_PATH = fileURLToPath(import.meta.url);
export const SCRIPT_DIR = dirname(SCRIPT_PATH);
/** apps/desktop。 */
export const APP_ROOT = resolve(SCRIPT_DIR, "..");
/** 仓库根。 */
export const REPO_ROOT = resolve(APP_ROOT, "..", "..");
export const DEFAULT_SCHEMA_PATH = resolve(REPO_ROOT, "protocol", "schema.json");
export const DEFAULT_OUTPUT_PATH = resolve(APP_ROOT, "src", "api", "protocolTypes.ts");

const GENERATOR_RELATIVE = "apps/desktop/scripts/gen-protocol-types.mjs";
const REF_PREFIX = "#/$defs/";
const IDENTIFIER = /^[A-Za-z_$][A-Za-z0-9_$]*$/;

/** 生成器支持的节点关键字；出现其它关键字时直接报错，避免静默漏实现。 */
const SUPPORTED_NODE_KEYS = new Set([
  "$ref",
  "type",
  "const",
  "enum",
  "anyOf",
  "oneOf",
  "properties",
  "required",
  "additionalProperties",
  "items",
  "description",
  "title",
  "default",
  "examples",
  "minLength",
  "maxLength",
  "minimum",
  "maximum",
  "exclusiveMinimum",
  "exclusiveMaximum",
]);

/** 运行时可执行校验的 schema 子集类型（手写在模板里，与 protocol/schema.json 的子集一一对应）。 */
const RUNTIME_SPEC_TYPES = `/** 运行时校验用的 JSON Schema 子集（只覆盖 protocol/schema.json 实际用到的关键字）。 */
export type ProtocolSchemaNode =
  | { readonly kind: "unknown" }
  | { readonly kind: "never" }
  | { readonly kind: "string"; readonly minLength?: number; readonly maxLength?: number }
  | {
      readonly kind: "number" | "integer";
      readonly minimum?: number;
      readonly maximum?: number;
      readonly exclusiveMinimum?: number;
      readonly exclusiveMaximum?: number;
    }
  | { readonly kind: "boolean" }
  | { readonly kind: "null" }
  | { readonly kind: "literal"; readonly value: string | number | boolean }
  | { readonly kind: "enum"; readonly values: readonly (string | number)[] }
  | { readonly kind: "ref"; readonly target: string }
  | { readonly kind: "array"; readonly items: ProtocolSchemaNode }
  | {
      readonly kind: "object";
      readonly properties: Readonly<Record<string, ProtocolPropertySpec>>;
      readonly additionalProperties: boolean;
    }
  | { readonly kind: "union"; readonly options: readonly ProtocolSchemaNode[] };

/** 对象属性：是否必填 + 值 schema。 */
export interface ProtocolPropertySpec {
  readonly schema: ProtocolSchemaNode;
  readonly required: boolean;
}

/** 一条消息在运行时的校验描述：方向、信封字段、载荷 schema。 */
export interface ProtocolMessageSpec {
  readonly type: string;
  readonly direction: MessageDirection;
  readonly payload: ProtocolSchemaNode;
  readonly envelopeKeys: readonly string[];
  readonly envelopeRequired: readonly string[];
  readonly envelopeAdditionalProperties: boolean;
}`;

function fail(message) {
  throw new Error(`[gen-protocol-types] ${message}`);
}

function readJson(filePath) {
  let raw;
  try {
    raw = readFileSync(filePath, "utf8");
  } catch (error) {
    const reason = error instanceof Error ? error.message : String(error);
    fail(`读取失败：${filePath}（${reason}）`);
  }
  try {
    return JSON.parse(raw);
  } catch (error) {
    const reason = error instanceof Error ? error.message : String(error);
    fail(`不是合法 JSON：${filePath}（${reason}）`);
  }
}

function resolveRef(ref, where) {
  if (typeof ref !== "string" || !ref.startsWith(REF_PREFIX)) {
    fail(`${where}：只支持 ${REF_PREFIX} 形式的 $ref，实际为 ${JSON.stringify(ref)}`);
  }
  return ref.slice(REF_PREFIX.length);
}

function literal(value) {
  if (typeof value === "string" || typeof value === "boolean") return JSON.stringify(value);
  if (typeof value === "number") {
    if (!Number.isFinite(value)) fail(`const/enum 数值不合法：${String(value)}`);
    return JSON.stringify(value);
  }
  fail(`const/enum 暂不支持 ${typeof value}`);
  return "";
}

function propertyKey(name) {
  return IDENTIFIER.test(name) ? name : JSON.stringify(name);
}

function assertSupportedNode(node, where) {
  if (node === true || node === false) return;
  if (!node || typeof node !== "object" || Array.isArray(node)) {
    fail(`${where}：JSON Schema 节点必须是对象或布尔值`);
  }
  for (const key of Object.keys(node)) {
    if (!SUPPORTED_NODE_KEYS.has(key)) {
      fail(
        `${where}：生成器暂不支持 JSON Schema 关键字 "${key}"，请先在 ${GENERATOR_RELATIVE} 中实现`,
      );
    }
  }
}

function requiredKeys(node, where) {
  const required = node.required ?? [];
  if (!Array.isArray(required) || required.some((name) => typeof name !== "string")) {
    fail(`${where}：required 必须是字符串数组`);
  }
  return new Set(required);
}

function assertObjectShape(node, where) {
  if (node.properties !== undefined) {
    if (!node.properties || typeof node.properties !== "object" || Array.isArray(node.properties)) {
      fail(`${where}：properties 必须是对象`);
    }
  }
  if (node.additionalProperties !== undefined && typeof node.additionalProperties !== "boolean") {
    fail(`${where}：additionalProperties 只支持布尔值（当前 schema 子集）`);
  }
  if (
    node.items !== undefined &&
    typeof node.items !== "object" &&
    typeof node.items !== "boolean"
  ) {
    fail(`${where}：items 必须是对象或布尔值`);
  }
}

function needsParens(tsType) {
  return tsType.includes("|");
}

/** 把 schema 节点转成 TS 类型表达式。 */
function typeOf(node, where) {
  assertSupportedNode(node, where);
  if (node === true) return "unknown";
  if (node === false) return "never";
  if (typeof node.$ref === "string") return resolveRef(node.$ref, where);
  if (Object.prototype.hasOwnProperty.call(node, "const")) return literal(node.const);
  if (Array.isArray(node.enum)) {
    if (node.enum.length === 0) fail(`${where}：enum 不能为空`);
    return node.enum.map(literal).join(" | ");
  }
  if (Array.isArray(node.anyOf) || Array.isArray(node.oneOf)) {
    const keyword = Array.isArray(node.anyOf) ? "anyOf" : "oneOf";
    const options = node[keyword].map((option, index) =>
      typeOf(option, `${where}.${keyword}[${index}]`),
    );
    const unique = [...new Set(options)];
    return unique.length === 1 ? unique[0] : unique.join(" | ");
  }
  if (Array.isArray(node.type)) {
    const options = node.type.map((type) => typeOf({ ...node, type }, `${where}<${type}>`));
    return [...new Set(options)].join(" | ");
  }
  if (node.type === "object" || (node.type === undefined && node.properties)) {
    return objectTypeLiteral(node, where);
  }
  switch (node.type) {
    case "string":
      return "string";
    case "integer":
    case "number":
      return "number";
    case "boolean":
      return "boolean";
    case "null":
      return "null";
    case "array": {
      const items = node.items === undefined ? "unknown" : typeOf(node.items, `${where}[]`);
      return needsParens(items) ? `(${items})[]` : `${items}[]`;
    }
    default:
      fail(`${where}：不支持的 type ${JSON.stringify(node.type)}`);
      return "";
  }
}

function objectTypeLiteral(node, where) {
  assertObjectShape(node, where);
  const properties = node.properties ?? {};
  const required = requiredKeys(node, where);
  const names = Object.keys(properties);
  if (names.length === 0) {
    return node.additionalProperties === true ? "Record<string, unknown>" : "Record<string, never>";
  }
  const members = names.map((name) => {
    const optional = required.has(name) ? "" : "?";
    return `${propertyKey(name)}${optional}: ${typeOf(properties[name], `${where}.${name}`)};`;
  });
  if (node.additionalProperties === true) {
    members.push("[key: string]: unknown;");
  }
  return `{ ${members.join(" ")} }`;
}

function renderJsDoc(description, indent) {
  if (typeof description !== "string" || description.trim().length === 0) return "";
  const lines = description
    .replace(/\r\n/g, "\n")
    .replace(/\*\//g, "*\\/")
    .split("\n")
    .map((line) => line.trimEnd());
  while (lines.length > 0 && lines[0].trim().length === 0) lines.shift();
  while (lines.length > 0 && lines[lines.length - 1].trim().length === 0) lines.pop();
  if (lines.length === 0) return "";
  const body = lines.map((line) => (line.length > 0 ? `${indent} * ${line}` : `${indent} *`));
  return [`${indent}/**`, ...body, `${indent} */`].join("\n") + "\n";
}

function renderInterface(name, node, where) {
  const properties = node.properties;
  const required = requiredKeys(node, where);
  const lines = [`export interface ${name} {`];
  for (const [propName, propSchema] of Object.entries(properties)) {
    const doc = renderJsDoc(propSchema.description, "  ");
    if (doc.length > 0) lines.push(doc.trimEnd());
    const optional = required.has(propName) ? "" : "?";
    lines.push(
      `  ${propertyKey(propName)}${optional}: ${typeOf(propSchema, `${where}.${propName}`)};`,
    );
  }
  if (node.additionalProperties === true) {
    lines.push("  /** 允许协议未定义的额外字段（schema: additionalProperties=true）。 */");
    lines.push("  [key: string]: unknown;");
  }
  lines.push("}");
  return lines.join("\n");
}

function renderDefType(name, node) {
  const where = `$defs.${name}`;
  assertSupportedNode(node, where);
  const doc = renderJsDoc(node.description, "");
  if (node.type === "object" || (node.type === undefined && node.properties)) {
    assertObjectShape(node, where);
    if (Object.keys(node.properties ?? {}).length > 0) {
      return `${doc}${renderInterface(name, node, where)}`;
    }
    const additional = node.additionalProperties === true;
    return `${doc}export type ${name} = ${additional ? "Record<string, unknown>" : "Record<string, never>"};`;
  }
  return `${doc}export type ${name} = ${typeOf(node, where)};`;
}

/** 把 schema 节点转成运行时描述对象（JSON 可序列化，键顺序固定）。 */
function schemaNodeOf(node, where) {
  assertSupportedNode(node, where);
  if (node === true || node === undefined) return { kind: "unknown" };
  if (node === false) return { kind: "never" };
  if (typeof node.$ref === "string") {
    return { kind: "ref", target: resolveRef(node.$ref, where) };
  }
  if (Object.prototype.hasOwnProperty.call(node, "const")) {
    return { kind: "literal", value: node.const };
  }
  if (Array.isArray(node.enum)) {
    if (node.enum.length === 0) fail(`${where}：enum 不能为空`);
    return { kind: "enum", values: node.enum };
  }
  if (Array.isArray(node.anyOf) || Array.isArray(node.oneOf)) {
    const keyword = Array.isArray(node.anyOf) ? "anyOf" : "oneOf";
    const options = node[keyword].map((option, index) =>
      schemaNodeOf(option, `${where}.${keyword}[${index}]`),
    );
    return { kind: "union", options };
  }
  if (Array.isArray(node.type)) {
    const options = node.type.map((type) => schemaNodeOf({ ...node, type }, `${where}<${type}>`));
    return { kind: "union", options };
  }
  switch (node.type) {
    case "string": {
      const out = { kind: "string" };
      if (typeof node.minLength === "number") out.minLength = node.minLength;
      if (typeof node.maxLength === "number") out.maxLength = node.maxLength;
      return out;
    }
    case "integer":
    case "number": {
      const out = { kind: node.type };
      if (typeof node.minimum === "number") out.minimum = node.minimum;
      if (typeof node.maximum === "number") out.maximum = node.maximum;
      if (typeof node.exclusiveMinimum === "number") out.exclusiveMinimum = node.exclusiveMinimum;
      if (typeof node.exclusiveMaximum === "number") out.exclusiveMaximum = node.exclusiveMaximum;
      return out;
    }
    case "boolean":
      return { kind: "boolean" };
    case "null":
      return { kind: "null" };
    case "array":
      return { kind: "array", items: schemaNodeOf(node.items, `${where}[]`) };
    case "object": {
      assertObjectShape(node, where);
      const required = requiredKeys(node, where);
      const properties = {};
      for (const [name, propSchema] of Object.entries(node.properties ?? {})) {
        properties[name] = {
          required: required.has(name),
          schema: schemaNodeOf(propSchema, `${where}.${name}`),
        };
      }
      return {
        kind: "object",
        properties,
        additionalProperties: node.additionalProperties === true,
      };
    }
    case undefined:
      if (node.properties) return schemaNodeOf({ ...node, type: "object" }, where);
      fail(`${where}：缺少 type，无法生成运行时描述`);
      return { kind: "unknown" };
    default:
      fail(`${where}：不支持的 type ${JSON.stringify(node.type)}`);
      return { kind: "unknown" };
  }
}

/** 递归收集某个 schema 节点内出现的 $ref 定义名。 */
function collectRefs(node, found = new Set()) {
  if (!node || typeof node !== "object") return found;
  if (Array.isArray(node)) {
    for (const item of node) collectRefs(item, found);
    return found;
  }
  if (typeof node.$ref === "string") found.add(resolveRef(node.$ref, "collectRefs"));
  for (const value of Object.values(node)) {
    if (value && typeof value === "object") collectRefs(value, found);
  }
  return found;
}

function readSchemaModel(schemaPath) {
  const schema = readJson(schemaPath);
  if (!schema || typeof schema !== "object" || Array.isArray(schema)) {
    fail("schema 根必须是对象");
  }
  const defs = schema.$defs;
  if (!defs || typeof defs !== "object" || Array.isArray(defs)) fail("schema 缺少 $defs 对象");
  if (!Array.isArray(schema.oneOf) || schema.oneOf.length === 0) {
    fail("schema 根缺少 oneOf 消息联合");
  }
  if (!schema.discriminator || schema.discriminator.propertyName !== "type") {
    fail('schema 根缺少 discriminator.propertyName="type"');
  }
  const version = schema["x-protocol-version"];
  if (typeof version !== "string" || version.length === 0) fail("schema 缺少 x-protocol-version");

  const typeGroups = schema["x-message-types"];
  if (!typeGroups || typeof typeGroups !== "object") fail("schema 缺少 x-message-types");
  for (const group of ["clientToServer", "serverToClient", "all"]) {
    if (!Array.isArray(typeGroups[group])) fail(`x-message-types.${group} 必须是数组`);
    if (new Set(typeGroups[group]).size !== typeGroups[group].length) {
      fail(`x-message-types.${group} 存在重复项`);
    }
  }

  const directionOf = new Map();
  for (const type of typeGroups.clientToServer) directionOf.set(type, "clientToServer");
  for (const type of typeGroups.serverToClient) {
    if (directionOf.has(type)) fail(`x-message-types：${type} 同时出现在两个方向`);
    directionOf.set(type, "serverToClient");
  }

  const expectedAll = [...typeGroups.clientToServer, ...typeGroups.serverToClient].sort();
  if (JSON.stringify([...typeGroups.all].sort()) !== JSON.stringify(expectedAll)) {
    fail("x-message-types.all 与 clientToServer ∪ serverToClient 不一致");
  }

  const messages = schema.oneOf.map((entry, index) => {
    if (
      !entry ||
      typeof entry !== "object" ||
      Array.isArray(entry) ||
      typeof entry.$ref !== "string"
    ) {
      fail(`oneOf[${index}] 必须是 $ref`);
    }
    const defName = resolveRef(entry.$ref, `oneOf[${index}]`);
    const def = defs[defName];
    if (!def) fail(`oneOf[${index}] 引用了不存在的定义 ${defName}`);
    if (def.type !== "object") fail(`$defs.${defName} 必须是 object`);
    const typeNode = def.properties?.type;
    const type = typeNode?.const;
    if (typeof type !== "string") fail(`$defs.${defName}.properties.type.const 必须是字符串`);
    const payloadNode = def.properties?.payload;
    if (!payloadNode || typeof payloadNode !== "object" || typeof payloadNode.$ref !== "string") {
      fail(`$defs.${defName}.properties.payload 必须是 $ref`);
    }
    const payloadDefName = resolveRef(payloadNode.$ref, `$defs.${defName}.payload`);
    if (!defs[payloadDefName]) {
      fail(`$defs.${defName}.properties.payload 引用了不存在的定义 ${payloadDefName}`);
    }
    return {
      defName,
      type,
      payloadDefName,
      envelopeKeys: Object.keys(def.properties ?? {}).sort(),
      envelopeRequired: [...requiredKeys(def, `$defs.${defName}`)].sort(),
      envelopeAdditionalProperties: def.additionalProperties === true,
    };
  });

  const messageTypes = messages.map((message) => message.type).sort();
  if (JSON.stringify(messageTypes) !== JSON.stringify(expectedAll)) {
    fail("oneOf 消息清单与 x-message-types.all 不一致");
  }
  const mapping = schema.discriminator.mapping;
  if (mapping) {
    if (Object.keys(mapping).length !== messages.length) {
      fail("discriminator.mapping 与 oneOf 消息数量不一致");
    }
    for (const message of messages) {
      if (mapping[message.type] !== `${REF_PREFIX}${message.defName}`) {
        fail(
          `discriminator.mapping["${message.type}"] 与 oneOf 中的定义 ${message.defName} 不一致`,
        );
      }
    }
  }

  // 运行时描述只需要消息载荷可达的定义（信封定义由类型层覆盖）。
  const reachable = new Set();
  const visit = (name) => {
    if (reachable.has(name)) return;
    const def = defs[name];
    if (!def) fail(`运行时引用缺少定义 ${name}`);
    reachable.add(name);
    for (const ref of collectRefs(def)) visit(ref);
  };
  for (const message of messages) visit(message.payloadDefName);

  const runtimeDefs = {};
  for (const name of [...reachable].sort()) {
    runtimeDefs[name] = schemaNodeOf(defs[name], `$defs.${name}`);
  }

  const runtimeMessages = messages.map((message) => ({
    type: message.type,
    direction: directionOf.get(message.type),
    payload: { kind: "ref", target: message.payloadDefName },
    envelopeKeys: message.envelopeKeys,
    envelopeRequired: message.envelopeRequired,
    envelopeAdditionalProperties: message.envelopeAdditionalProperties,
  }));

  return {
    schemaPath,
    version,
    defs,
    messages,
    runtimeDefs,
    runtimeMessages,
    typeGroups,
  };
}

function renderHeader(model) {
  const clientCount = model.typeGroups.clientToServer.length;
  const serverCount = model.typeGroups.serverToClient.length;
  return `/**
 * 本文件由 ${GENERATOR_RELATIVE} 从 protocol/schema.json 生成，请勿手改。
 *
 * 唯一事实来源：protocol/schema.json（JSON Schema draft 2020-12，schema 版本 ${model.version}）。
 * 重新生成（在 apps/desktop 下）：npm run gen:protocol-types
 * 只校验产物是否最新：npm run check:protocol-types（不一致时非零退出，CI 用）
 *
 * 本文件只含「类型 + 运行时 schema 描述」；sendMessage / parseIncoming 等手写入口在 ./protocol.ts。
 * 覆盖 ${model.messages.length} 条消息：C→S ${clientCount} 条、S→C ${serverCount} 条。
 */`;
}

function renderTypeCatalog(model) {
  const { version, typeGroups } = model;
  return [
    `/** 协议版本，来自 schema.json 的 x-protocol-version。 */`,
    `export const PROTOCOL_VERSION = ${literal(version)} as const;`,
    "",
    "/** 消息方向（与 schema 的 x-message-types 分组对应）。 */",
    'export type MessageDirection = "clientToServer" | "serverToClient";',
    "",
    `/** C→S 消息类型（${typeGroups.clientToServer.length} 条）。 */`,
    `export const CLIENT_TO_SERVER_TYPES = [${typeGroups.clientToServer.map(literal).join(", ")}] as const;`,
    "",
    `/** S→C 消息类型（${typeGroups.serverToClient.length} 条）。 */`,
    `export const SERVER_TO_CLIENT_TYPES = [${typeGroups.serverToClient.map(literal).join(", ")}] as const;`,
    "",
    `/** 全部消息类型（${typeGroups.all.length} 条）。 */`,
    `export const MESSAGE_TYPES = [${typeGroups.all.map(literal).join(", ")}] as const;`,
    "",
    "export type ClientMessageType = (typeof CLIENT_TO_SERVER_TYPES)[number];",
    "export type ServerMessageType = (typeof SERVER_TO_CLIENT_TYPES)[number];",
    "export type MessageType = (typeof MESSAGE_TYPES)[number];",
  ].join("\n");
}

function renderTypeSection(model) {
  return Object.keys(model.defs)
    .sort()
    .map((name) => renderDefType(name, model.defs[name]))
    .join("\n\n");
}

function renderUnionSection(model) {
  const members = model.messages.map((message) => message.defName).join(" | ");
  const clientCount = model.typeGroups.clientToServer.length;
  const serverCount = model.typeGroups.serverToClient.length;
  return [
    `/** 全部 ${model.messages.length} 条消息的判别联合；按 type 收窄 payload。 */`,
    `export type ProtocolMessage = ${members};`,
    "",
    `/** 客户端 → 服务端消息（${clientCount} 条）。 */`,
    "export type ClientMessage = Extract<ProtocolMessage, { type: ClientMessageType }>;",
    `/** 服务端 → 客户端消息（${serverCount} 条）。 */`,
    "export type ServerMessage = Extract<ProtocolMessage, { type: ServerMessageType }>;",
    "",
    "/** 按 type 取出对应消息类型（判别联合的辅助类型）。 */",
    "export type MessageOfType<T extends MessageType> = Extract<ProtocolMessage, { type: T }>;",
    'export type PayloadOfType<T extends MessageType> = MessageOfType<T>["payload"];',
    "export type ClientMessageOfType<T extends ClientMessageType> = Extract<ClientMessage, { type: T }>;",
    'export type ClientPayloadOfType<T extends ClientMessageType> = ClientMessageOfType<T>["payload"];',
    "",
    "/** 发往服务端的信封；type 与 payload 由编译器绑定。 */",
    "export type OutgoingEnvelope<T extends ClientMessageType = ClientMessageType> = {",
    "  type: T;",
    "  payload: ClientPayloadOfType<T>;",
    "};",
  ].join("\n");
}

function renderRuntimeSection(model) {
  return [
    RUNTIME_SPEC_TYPES,
    "",
    "/** 消息载荷可递归引用的 schema 定义（仅包含可达定义，来自 $defs）。 */",
    `export const PROTOCOL_DEFS: Readonly<Record<string, ProtocolSchemaNode>> = ${JSON.stringify(
      model.runtimeDefs,
      null,
      2,
    )};`,
    "",
    "/** 每条消息的信封与载荷校验描述，顺序与 schema 根 oneOf 一致。 */",
    `export const PROTOCOL_MESSAGES: readonly ProtocolMessageSpec[] = ${JSON.stringify(
      model.runtimeMessages,
      null,
      2,
    )};`,
  ].join("\n");
}

function buildSource(model) {
  return (
    [
      renderHeader(model),
      renderTypeCatalog(model),
      renderTypeSection(model),
      renderUnionSection(model),
      renderRuntimeSection(model),
    ].join("\n\n") + "\n"
  );
}

/**
 * 渲染产物（不写盘）。返回的字符串即为提交到仓库的文件内容。
 * @param {{ schemaPath?: string, outputPath?: string }} [options]
 * @returns {Promise<string>}
 */
export async function renderProtocolTypes(options = {}) {
  const outputPath = options.outputPath ?? DEFAULT_OUTPUT_PATH;
  const schemaPath = options.schemaPath ?? DEFAULT_SCHEMA_PATH;
  const model = readSchemaModel(schemaPath);
  const source = buildSource(model);
  const resolvedConfig = (await prettier.resolveConfig(outputPath)) ?? {};
  // 显式固定 LF：Windows/CI 两边字节一致，且与仓库 .gitattributes（eol=lf）一致。
  return await prettier.format(source, {
    ...resolvedConfig,
    filepath: outputPath,
    endOfLine: "lf",
  });
}

/**
 * 生成并写入产物。
 * @param {{ schemaPath?: string, outputPath?: string }} [options]
 * @returns {Promise<{ outputPath: string, content: string }>}
 */
export async function writeProtocolTypes(options = {}) {
  const outputPath = options.outputPath ?? DEFAULT_OUTPUT_PATH;
  const content = await renderProtocolTypes({ ...options, outputPath });
  mkdirSync(dirname(outputPath), { recursive: true });
  writeFileSync(outputPath, content, "utf8");
  return { outputPath, content };
}

function findFirstDiff(expected, actual) {
  const expectedLines = expected.split("\n");
  const actualLines = actual.split("\n");
  const limit = Math.max(expectedLines.length, actualLines.length);
  for (let index = 0; index < limit; index += 1) {
    if (expectedLines[index] !== actualLines[index]) {
      return {
        line: index + 1,
        expected: expectedLines[index] ?? "<文件结束>",
        actual: actualLines[index] ?? "<文件结束>",
      };
    }
  }
  return null;
}

function truncate(text, maxLength = 80) {
  return text.length <= maxLength ? text : `${text.slice(0, maxLength)}…`;
}

/**
 * 校验产物是否与 schema 一致（等于 CLI 的 --check）。
 * @param {{ schemaPath?: string, outputPath?: string }} [options]
 * @returns {Promise<{ ok: boolean, outputPath: string, message: string, line: number | null }>}
 */
export async function checkProtocolTypes(options = {}) {
  const outputPath = options.outputPath ?? DEFAULT_OUTPUT_PATH;
  const expected = await renderProtocolTypes({ ...options, outputPath });
  if (!existsSync(outputPath)) {
    return {
      ok: false,
      outputPath,
      line: null,
      message: `产物不存在：${outputPath}；请运行 node scripts/gen-protocol-types.mjs`,
    };
  }
  const actual = readFileSync(outputPath, "utf8").replace(/\r\n/g, "\n");
  const diff = findFirstDiff(expected, actual);
  if (!diff) {
    return {
      ok: true,
      outputPath,
      line: null,
      message: `产物与 protocol/schema.json 一致（${relative(REPO_ROOT, outputPath)}）`,
    };
  }
  return {
    ok: false,
    outputPath,
    line: diff.line,
    message:
      `产物与 protocol/schema.json 不一致（第 ${diff.line} 行）：` +
      `期望 ${truncate(JSON.stringify(diff.expected))}，实际 ${truncate(JSON.stringify(diff.actual))}；` +
      "请运行 node scripts/gen-protocol-types.mjs",
  };
}

const USAGE = `用法：node scripts/gen-protocol-types.mjs [--check]

  无参数     生成 src/api/protocolTypes.ts
  --check    只校验产物是否与 protocol/schema.json 一致；不一致时退出码 1
  --help     显示本帮助`;

async function main(argv) {
  if (argv.includes("--help") || argv.includes("-h")) {
    console.log(USAGE);
    return 0;
  }
  const unknownArgs = argv.filter((arg) => arg !== "--check");
  if (unknownArgs.length > 0) {
    console.error(`未知参数：${unknownArgs.join(" ")}\n\n${USAGE}`);
    return 2;
  }
  if (argv.includes("--check")) {
    const result = await checkProtocolTypes();
    if (result.ok) {
      console.log(`✓ ${result.message}`);
      return 0;
    }
    console.error(`✗ ${result.message}`);
    return 1;
  }
  const { outputPath, content } = await writeProtocolTypes();
  const lineCount = content.trimEnd().split("\n").length;
  console.log(`✓ 已生成 ${relative(REPO_ROOT, outputPath)}（${lineCount} 行）`);
  return 0;
}

function isInvokedDirectly() {
  const entry = process.argv[1];
  if (!entry) return false;
  return resolve(entry).toLowerCase() === SCRIPT_PATH.toLowerCase();
}

if (isInvokedDirectly()) {
  main(process.argv.slice(2))
    .then((exitCode) => {
      process.exitCode = exitCode;
    })
    .catch((error) => {
      console.error(error instanceof Error ? error.message : String(error));
      process.exitCode = 1;
    });
}
