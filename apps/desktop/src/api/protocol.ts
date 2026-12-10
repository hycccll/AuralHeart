/**
 * 协议运行时的类型安全入口（手写，唯一）。类型与运行时 schema 描述由
 * `protocolTypes.ts` 从 protocol/schema.json 生成，本文件不重复定义任何字段。
 *
 * 只做「构造 / 解析 / 校验」，不发请求；真实发送仍在 `client.ts`（T1-3 接 WS 时复用本文件）。
 */
import {
  CLIENT_TO_SERVER_TYPES,
  MESSAGE_TYPES,
  PROTOCOL_DEFS,
  PROTOCOL_MESSAGES,
  SERVER_TO_CLIENT_TYPES,
  type ClientMessage,
  type ClientMessageOfType,
  type ClientMessageType,
  type ClientPayloadOfType,
  type MessageDirection,
  type MessageType,
  type ProtocolMessage,
  type ProtocolMessageSpec,
  type ProtocolSchemaNode,
  type ServerMessage,
  type ServerMessageType,
} from "./protocolTypes";

export * from "./protocolTypes";

/** 解析失败的错误码：与后端 `ProtocolError` 的 `protocol_error` / `unknown_message` 对齐。 */
export type ProtocolParseCode = "protocol_error" | "unknown_message";

export interface ProtocolParseError {
  code: ProtocolParseCode;
  message: string;
  /** 出错字段路径；信封级错误为 `type` 或空字符串，载荷错误形如 `payload.text`。 */
  path: string;
}

export type ParseResult<T> = { ok: true; message: T } | { ok: false; error: ProtocolParseError };

const DIRECTION_LABELS: Record<MessageDirection, string> = {
  clientToServer: "客户端",
  serverToClient: "服务端",
};

const SPECS_BY_TYPE: ReadonlyMap<string, ProtocolMessageSpec> = new Map(
  PROTOCOL_MESSAGES.map((spec) => [spec.type, spec] as const),
);

const MESSAGE_TYPE_SET: ReadonlySet<string> = new Set(MESSAGE_TYPES);
const CLIENT_TYPE_SET: ReadonlySet<string> = new Set(CLIENT_TO_SERVER_TYPES);
const SERVER_TYPE_SET: ReadonlySet<string> = new Set(SERVER_TO_CLIENT_TYPES);

interface ValidationIssue {
  path: string;
  reason: string;
}

function issue(path: string, reason: string): ValidationIssue {
  return { path, reason };
}

function jsonKind(value: unknown): string {
  if (value === null) return "null";
  if (Array.isArray(value)) return "数组";
  switch (typeof value) {
    case "string":
      return "字符串";
    case "number":
      return "数字";
    case "boolean":
      return "布尔值";
    case "object":
      return "对象";
    case "undefined":
      return "undefined";
    default:
      return typeof value;
  }
}

function parseFailure(code: ProtocolParseCode, path: string, reason: string) {
  return {
    ok: false as const,
    error: { code, path, message: path.length > 0 ? `${path}：${reason}` : reason },
  };
}

/**
 * 按生成的 schema 描述递归校验一个值。
 * 返回 null 表示通过；否则返回第一条错误（带字段路径），不抛异常。
 */
function validateValue(
  value: unknown,
  node: ProtocolSchemaNode,
  path: string,
  depth = 0,
): ValidationIssue | null {
  if (depth > 32) return issue(path, "嵌套层级过深（可能存在环引用）");
  switch (node.kind) {
    case "unknown":
      return null;
    case "never":
      return issue(path, "不允许出现");
    case "ref": {
      const target = PROTOCOL_DEFS[node.target];
      if (!target) return issue(path, `引用了未生成的 schema 定义 ${node.target}`);
      return validateValue(value, target, path, depth + 1);
    }
    case "literal":
      return Object.is(value, node.value)
        ? null
        : issue(path, `必须等于 ${JSON.stringify(node.value)}，实际为 ${jsonKind(value)}`);
    case "enum":
      return node.values.some((entry) => entry === value)
        ? null
        : issue(path, `必须是 ${node.values.join(" / ")} 之一，实际为 ${jsonKind(value)}`);
    case "string": {
      if (typeof value !== "string") return issue(path, `应为字符串，实际为 ${jsonKind(value)}`);
      if (node.minLength !== undefined && value.length < node.minLength) {
        return issue(path, `长度不得小于 ${node.minLength}`);
      }
      if (node.maxLength !== undefined && value.length > node.maxLength) {
        return issue(path, `长度不得大于 ${node.maxLength}`);
      }
      return null;
    }
    case "number":
    case "integer": {
      if (typeof value !== "number" || !Number.isFinite(value)) {
        return issue(
          path,
          `应为${node.kind === "integer" ? "整数" : "数字"}，实际为 ${jsonKind(value)}`,
        );
      }
      if (node.kind === "integer" && !Number.isInteger(value)) {
        return issue(path, "应为整数，实际为带小数的数字");
      }
      if (node.minimum !== undefined && value < node.minimum) {
        return issue(path, `不得小于 ${node.minimum}`);
      }
      if (node.maximum !== undefined && value > node.maximum) {
        return issue(path, `不得大于 ${node.maximum}`);
      }
      if (node.exclusiveMinimum !== undefined && value <= node.exclusiveMinimum) {
        return issue(path, `必须大于 ${node.exclusiveMinimum}`);
      }
      if (node.exclusiveMaximum !== undefined && value >= node.exclusiveMaximum) {
        return issue(path, `必须小于 ${node.exclusiveMaximum}`);
      }
      return null;
    }
    case "boolean":
      return typeof value === "boolean"
        ? null
        : issue(path, `应为布尔值，实际为 ${jsonKind(value)}`);
    case "null":
      return value === null ? null : issue(path, `应为 null，实际为 ${jsonKind(value)}`);
    case "array": {
      if (!Array.isArray(value)) return issue(path, `应为数组，实际为 ${jsonKind(value)}`);
      for (let index = 0; index < value.length; index += 1) {
        const childIssue = validateValue(value[index], node.items, `${path}[${index}]`, depth + 1);
        if (childIssue) return childIssue;
      }
      return null;
    }
    case "union": {
      const reasons: string[] = [];
      for (const option of node.options) {
        const childIssue = validateValue(value, option, path, depth + 1);
        if (!childIssue) return null;
        reasons.push(childIssue.reason);
      }
      return issue(path, `不符合任何允许的形态（${reasons.join("；")}）`);
    }
    case "object": {
      if (typeof value !== "object" || value === null || Array.isArray(value)) {
        return issue(path, `应为对象，实际为 ${jsonKind(value)}`);
      }
      const record = value as Record<string, unknown>;
      for (const [name, property] of Object.entries(node.properties)) {
        const present = name in record && record[name] !== undefined;
        if (!present) {
          if (property.required) return issue(`${path}.${name}`, "缺失（必填字段）");
          continue;
        }
        const childIssue = validateValue(
          record[name],
          property.schema,
          `${path}.${name}`,
          depth + 1,
        );
        if (childIssue) return childIssue;
      }
      if (!node.additionalProperties) {
        for (const key of Object.keys(record)) {
          if (key in node.properties) continue;
          if (record[key] === undefined) continue;
          return issue(`${path}.${key}`, "协议未定义字段（schema: additionalProperties=false）");
        }
      }
      return null;
    }
  }
}

function parseEnvelope(
  raw: unknown,
  expectedDirection: MessageDirection | "any",
): ParseResult<ProtocolMessage> {
  if (typeof raw !== "object" || raw === null || Array.isArray(raw)) {
    return parseFailure("protocol_error", "", `消息必须是 JSON 对象，实际为 ${jsonKind(raw)}`);
  }
  const record = raw as Record<string, unknown>;
  const type = record.type;
  if (typeof type !== "string") {
    return parseFailure("protocol_error", "type", "信封缺少字符串类型的 type（判别字段）");
  }
  const spec = SPECS_BY_TYPE.get(type);
  if (!spec) {
    return parseFailure(
      "unknown_message",
      "type",
      `未知消息类型 ${type}（不在 protocol/schema.json 的消息清单内）`,
    );
  }
  if (expectedDirection !== "any" && spec.direction !== expectedDirection) {
    return parseFailure(
      "protocol_error",
      "type",
      `方向错误：${type} 只能由${DIRECTION_LABELS[spec.direction]}发送`,
    );
  }
  if (!spec.envelopeAdditionalProperties) {
    for (const key of Object.keys(record)) {
      if (!spec.envelopeKeys.includes(key)) {
        return parseFailure(
          "protocol_error",
          key,
          "信封出现协议未定义的字段（schema: additionalProperties=false）",
        );
      }
    }
  }
  for (const key of spec.envelopeRequired) {
    if (!(key in record) || record[key] === undefined) {
      return parseFailure("protocol_error", key, "信封缺少必填字段");
    }
  }
  const payloadIssue = validateValue(record.payload, spec.payload, "payload");
  if (payloadIssue) {
    return parseFailure("protocol_error", payloadIssue.path, payloadIssue.reason);
  }
  return { ok: true, message: record as unknown as ProtocolMessage };
}

/** 解析任意方向的协议消息（C→S 或 S→C），失败返回带路径的错误。 */
export function parseMessage(raw: unknown): ParseResult<ProtocolMessage> {
  return parseEnvelope(raw, "any");
}

/** 解析客户端发往服务端的消息；S→C 消息会以「方向错误」失败。 */
export function parseOutgoing(raw: unknown): ParseResult<ClientMessage> {
  const parsed = parseEnvelope(raw, "clientToServer");
  if (!parsed.ok) return parsed;
  return { ok: true, message: parsed.message as ClientMessage };
}

/** 解析服务端发来的消息；C→S 消息会以「方向错误」失败。 */
export function parseIncoming(raw: unknown): ParseResult<ServerMessage> {
  const parsed = parseEnvelope(raw, "serverToClient");
  if (!parsed.ok) return parsed;
  return { ok: true, message: parsed.message as ServerMessage };
}

/** 解析 S→C 的 JSON 文本（WS 帧直接进来的字符串）。 */
export function parseIncomingJson(text: string): ParseResult<ServerMessage> {
  let raw: unknown;
  try {
    raw = JSON.parse(text);
  } catch {
    return parseFailure("protocol_error", "", "消息不是合法 JSON");
  }
  return parseIncoming(raw);
}

function compactPayload<T extends object>(payload: T): T {
  const compacted: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(payload)) {
    if (value !== undefined) compacted[key] = value;
  }
  return compacted as T;
}

/**
 * 构造 C→S 消息信封（纯函数，不发请求）。
 * type 与 payload 由编译器绑定：传错载荷字段会在编译期报错。
 * 值为 undefined 的可选字段会被省略，与后端「序列化时省略 null 可选字段」一致。
 */
export function sendMessage<T extends ClientMessageType>(
  type: T,
  payload: ClientPayloadOfType<T>,
): ClientMessageOfType<T> {
  // 编译器无法把泛型 T 与判别联合成员一一对应，此处在类型入口处收口一次（payload 已由参数类型约束）。
  return { type, payload: compactPayload(payload) } as unknown as ClientMessageOfType<T>;
}

/** 是否为协议清单内的消息类型。 */
export function isMessageType(value: unknown): value is MessageType {
  return typeof value === "string" && MESSAGE_TYPE_SET.has(value);
}

/** 是否为 C→S 消息类型。 */
export function isClientMessageType(value: unknown): value is ClientMessageType {
  return typeof value === "string" && CLIENT_TYPE_SET.has(value);
}

/** 是否为 S→C 消息类型。 */
export function isServerMessageType(value: unknown): value is ServerMessageType {
  return typeof value === "string" && SERVER_TYPE_SET.has(value);
}

/** 判别联合的穷尽性检查：switch/if 漏掉分支时编译期报错。 */
export function assertNever(value: never): never {
  throw new Error(`未处理的消息类型：${JSON.stringify(value)}`);
}
