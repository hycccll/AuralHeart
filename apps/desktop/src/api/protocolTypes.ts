/**
 * 本文件由 apps/desktop/scripts/gen-protocol-types.mjs 从 protocol/schema.json 生成，请勿手改。
 *
 * 唯一事实来源：protocol/schema.json（JSON Schema draft 2020-12，schema 版本 1.0.0-p0）。
 * 重新生成（在 apps/desktop 下）：npm run gen:protocol-types
 * 只校验产物是否最新：npm run check:protocol-types（不一致时非零退出，CI 用）
 *
 * 本文件只含「类型 + 运行时 schema 描述」；sendMessage / parseIncoming 等手写入口在 ./protocol.ts。
 * 覆盖 18 条消息：C→S 9 条、S→C 9 条。
 */

/** 协议版本，来自 schema.json 的 x-protocol-version。 */
export const PROTOCOL_VERSION = "1.0.0-p0" as const;

/** 消息方向（与 schema 的 x-message-types 分组对应）。 */
export type MessageDirection = "clientToServer" | "serverToClient";

/** C→S 消息类型（9 条）。 */
export const CLIENT_TO_SERVER_TYPES = [
  "session.open",
  "chat.send",
  "chat.cancel",
  "action.done",
  "memory.list",
  "memory.delete",
  "memory.export",
  "settings.get",
  "settings.patch",
] as const;

/** S→C 消息类型（9 条）。 */
export const SERVER_TO_CLIENT_TYPES = [
  "chat.accepted",
  "chat.delta",
  "chat.done",
  "tool.status",
  "emotion.update",
  "memory.debug",
  "world.snapshot",
  "action.start",
  "error",
] as const;

/** 全部消息类型（18 条）。 */
export const MESSAGE_TYPES = [
  "session.open",
  "chat.send",
  "chat.cancel",
  "action.done",
  "memory.list",
  "memory.delete",
  "memory.export",
  "settings.get",
  "settings.patch",
  "chat.accepted",
  "chat.delta",
  "chat.done",
  "tool.status",
  "emotion.update",
  "memory.debug",
  "world.snapshot",
  "action.start",
  "error",
] as const;

export type ClientMessageType = (typeof CLIENT_TO_SERVER_TYPES)[number];
export type ServerMessageType = (typeof SERVER_TO_CLIENT_TYPES)[number];
export type MessageType = (typeof MESSAGE_TYPES)[number];

export interface ActionDone {
  type: "action.done";
  payload: ActionDonePayload;
}

/**
 * `action.done` 载荷。
 */
export interface ActionDonePayload {
  /**
   * 前端已播放/结束的动作 ID
   */
  actionId: string;
}

export interface ActionStart {
  type: "action.start";
  payload: ActionStartPayload;
}

/**
 * `action.start` 载荷。
 *
 * §8 未列动作细节；仅以 §8 ``action.done {actionId}`` 反推配对键 ``actionId``。
 * 动作种类/参数暂按允许额外字段透传，待 T6-3/T6-4 定稿。
 */
export interface ActionStartPayload {
  /**
   * 动作 ID，前端播放后以 action.done 回执
   */
  actionId: string;
  /** 允许协议未定义的额外字段（schema: additionalProperties=true）。 */
  [key: string]: unknown;
}

export interface ChatAccepted {
  type: "chat.accepted";
  payload: ChatAcceptedPayload;
}

/**
 * `chat.accepted` 载荷：服务端已把一批用户消息组成一个回合。
 */
export interface ChatAcceptedPayload {
  /**
   * 回合 ID；本回合后续 delta/done 都带它
   */
  turnId: string;
  /**
   * 本批用户消息在 messages 表中的 ID，按用户发送顺序
   */
  userMessageIds: string[];
  /**
   * reply=响应用户消息；proactive=角色主动发起
   */
  kind?: "reply" | "proactive";
}

export interface ChatCancel {
  type: "chat.cancel";
  payload: ChatCancelPayload;
}

/**
 * `chat.cancel` 载荷。
 */
export interface ChatCancelPayload {
  /**
   * 要取消的回合 ID
   */
  turnId: string;
}

export interface ChatDelta {
  type: "chat.delta";
  payload: ChatDeltaPayload;
}

/**
 * `chat.delta` 载荷。
 */
export interface ChatDeltaPayload {
  /**
   * 回合 ID
   */
  turnId: string;
  /**
   * 本条助手气泡的消息 ID（本轮内唯一）
   */
  messageId: string;
  /**
   * 本条气泡在本轮内的序号（从 0 起）
   */
  index: number;
  /**
   * 本轮增量文本
   */
  text: string;
}

export interface ChatDone {
  type: "chat.done";
  payload: ChatDonePayload;
}

/**
 * `chat.done` 载荷。
 */
export interface ChatDonePayload {
  /**
   * 回合 ID
   */
  turnId: string;
  /**
   * 本轮最后一条助手消息 ID（兼容字段）
   */
  messageId: string;
  /**
   * 本轮生成的全部助手消息 ID，按气泡顺序；空回复时为空列表
   */
  messageIds: string[];
  /**
   * 本轮工具调用摘要；元素结构 §8 未定义，P0 可为空数组
   */
  toolCalls: Record<string, unknown>[];
  /**
   * 模型结束原因（stop/length/tool_calls 等，原样透传上游 finish_reason）；§8 未定义，T2-6 追加的可选字段，未知时省略
   */
  finishReason?: string | null;
}

export interface ChatSend {
  type: "chat.send";
  payload: ChatSendPayload;
}

/**
 * `chat.send` 载荷。
 */
export interface ChatSendPayload {
  /**
   * 用户输入文本
   */
  text: string;
  /**
   * §8 只给出 attachments?，元素结构未定义；P0 文字对话不使用，保留透传
   */
  attachments?: Record<string, unknown>[] | null;
}

/**
 * 当前情绪状态；字段取自设计 v1 §9 的 emotion_state 列（协议用 camelCase）。
 */
export interface EmotionState {
  valence: number;
  arousal: number;
  energy: number;
  closeness: number;
  moodLabel: string;
}

export interface EmotionUpdate {
  type: "emotion.update";
  payload: EmotionUpdatePayload;
}

/**
 * `emotion.update` 载荷。
 */
export interface EmotionUpdatePayload {
  state: EmotionState;
  feeling: Feeling;
}

/**
 * `error.code` 枚举。
 *
 * 至少覆盖：协议错误、未知消息、模型不可用、工具超时、取消、内部错误。
 */
export type ErrorCode =
  | "protocol_error"
  | "unknown_message"
  | "model_unavailable"
  | "tool_timeout"
  | "cancelled"
  | "internal_error"
  | "not_found"
  | "invalid_settings"
  | "storage_error";

export interface ErrorMessage {
  type: "error";
  payload: ErrorPayload;
}

/**
 * `error` 载荷。
 */
export interface ErrorPayload {
  code: ErrorCode;
  /**
   * 可读错误信息
   */
  message: string;
  /**
   * 调用方是否可安全重试
   */
  retryable: boolean;
}

/**
 * 模型自评的四分量 + emotion（设计 v1 §6.1/§7.1）。
 */
export interface Feeling {
  /**
   * 情绪标签
   */
  emotion: string;
  trust: number;
  attachment: number;
  security: number;
  connection: number;
}

export interface MemoryDebug {
  type: "memory.debug";
  payload: MemoryDebugPayload;
}

/**
 * `memory.debug` 载荷。
 */
export interface MemoryDebugPayload {
  /**
   * 本轮实际注入上下文的记忆 ID
   */
  injectedIds: string[];
  /**
   * 本轮被压制、未注入的记忆 ID
   */
  suppressedIds: string[];
  /**
   * 预算/裁剪信息；§8 未定义内部键，结构由 T7-3a 调试接口定稿
   */
  budget: Record<string, unknown>;
}

export interface MemoryDelete {
  type: "memory.delete";
  payload: MemoryDeletePayload;
}

/**
 * `memory.delete` 载荷（§8 仅写「管理页」，键未定义，P0 透传）。
 */
export type MemoryDeletePayload = Record<string, unknown>;

export interface MemoryExport {
  type: "memory.export";
  payload: MemoryExportPayload;
}

/**
 * `memory.export` 载荷（§8 仅写「管理页」，键未定义，P0 透传）。
 */
export type MemoryExportPayload = Record<string, unknown>;

export interface MemoryList {
  type: "memory.list";
  payload: MemoryListPayload;
}

/**
 * `memory.list` 载荷（§8 仅写「管理页」，键未定义，P0 透传）。
 */
export type MemoryListPayload = Record<string, unknown>;

export interface SessionOpen {
  type: "session.open";
  payload: SessionOpenPayload;
}

/**
 * `session.open` 载荷。
 */
export interface SessionOpenPayload {
  /**
   * 角色 ID；P0 单角色
   */
  characterId: string;
  /**
   * 上下文窗口 token 预算（如 8192/32768/131072）
   */
  contextWindowTokens: number;
}

export interface SettingsGet {
  type: "settings.get";
  payload: SettingsGetPayload;
}

/**
 * `settings.get` 载荷：§8 未列出参数，P0 为空对象。
 */
export type SettingsGetPayload = Record<string, never>;

export interface SettingsPatch {
  type: "settings.patch";
  payload: SettingsPatchPayload;
}

/**
 * `settings.patch` 载荷（§8 仅写「配置」，键未定义，P0 透传）。
 */
export type SettingsPatchPayload = Record<string, unknown>;

export interface ToolStatus {
  type: "tool.status";
  payload: ToolStatusPayload;
}

/**
 * `tool.status` 载荷。
 */
export interface ToolStatusPayload {
  /**
   * 回合 ID
   */
  turnId: string;
  /**
   * 工具名，如 memory.search
   */
  tool: string;
  /**
   * 工具状态；§8 未定义取值集合，示例 running/succeeded/failed，待 T2-2 定稿
   */
  state: string;
}

export interface WorldSnapshot {
  type: "world.snapshot";
  payload: WorldSnapshotPayload;
}

/**
 * `world.snapshot` 载荷（§8 仅写「表现层用」，键未定义，P0 透传）。
 */
export type WorldSnapshotPayload = Record<string, unknown>;

/** 全部 18 条消息的判别联合；按 type 收窄 payload。 */
export type ProtocolMessage =
  | SessionOpen
  | ChatSend
  | ChatCancel
  | ActionDone
  | MemoryList
  | MemoryDelete
  | MemoryExport
  | SettingsGet
  | SettingsPatch
  | ChatAccepted
  | ChatDelta
  | ChatDone
  | ToolStatus
  | EmotionUpdate
  | MemoryDebug
  | WorldSnapshot
  | ActionStart
  | ErrorMessage;

/** 客户端 → 服务端消息（9 条）。 */
export type ClientMessage = Extract<ProtocolMessage, { type: ClientMessageType }>;
/** 服务端 → 客户端消息（9 条）。 */
export type ServerMessage = Extract<ProtocolMessage, { type: ServerMessageType }>;

/** 按 type 取出对应消息类型（判别联合的辅助类型）。 */
export type MessageOfType<T extends MessageType> = Extract<ProtocolMessage, { type: T }>;
export type PayloadOfType<T extends MessageType> = MessageOfType<T>["payload"];
export type ClientMessageOfType<T extends ClientMessageType> = Extract<ClientMessage, { type: T }>;
export type ClientPayloadOfType<T extends ClientMessageType> = ClientMessageOfType<T>["payload"];

/** 发往服务端的信封；type 与 payload 由编译器绑定。 */
export type OutgoingEnvelope<T extends ClientMessageType = ClientMessageType> = {
  type: T;
  payload: ClientPayloadOfType<T>;
};

/** 运行时校验用的 JSON Schema 子集（只覆盖 protocol/schema.json 实际用到的关键字）。 */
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
}

/** 消息载荷可递归引用的 schema 定义（仅包含可达定义，来自 $defs）。 */
export const PROTOCOL_DEFS: Readonly<Record<string, ProtocolSchemaNode>> = {
  ActionDonePayload: {
    kind: "object",
    properties: {
      actionId: {
        required: true,
        schema: {
          kind: "string",
          minLength: 1,
        },
      },
    },
    additionalProperties: false,
  },
  ActionStartPayload: {
    kind: "object",
    properties: {
      actionId: {
        required: true,
        schema: {
          kind: "string",
          minLength: 1,
        },
      },
    },
    additionalProperties: true,
  },
  ChatAcceptedPayload: {
    kind: "object",
    properties: {
      turnId: {
        required: true,
        schema: {
          kind: "string",
          minLength: 1,
        },
      },
      userMessageIds: {
        required: true,
        schema: {
          kind: "array",
          items: {
            kind: "string",
          },
        },
      },
      kind: {
        required: false,
        schema: {
          kind: "enum",
          values: ["reply", "proactive"],
        },
      },
    },
    additionalProperties: false,
  },
  ChatCancelPayload: {
    kind: "object",
    properties: {
      turnId: {
        required: true,
        schema: {
          kind: "string",
          minLength: 1,
        },
      },
    },
    additionalProperties: false,
  },
  ChatDeltaPayload: {
    kind: "object",
    properties: {
      turnId: {
        required: true,
        schema: {
          kind: "string",
          minLength: 1,
        },
      },
      messageId: {
        required: true,
        schema: {
          kind: "string",
          minLength: 1,
        },
      },
      index: {
        required: true,
        schema: {
          kind: "integer",
          minimum: 0,
        },
      },
      text: {
        required: true,
        schema: {
          kind: "string",
        },
      },
    },
    additionalProperties: false,
  },
  ChatDonePayload: {
    kind: "object",
    properties: {
      turnId: {
        required: true,
        schema: {
          kind: "string",
          minLength: 1,
        },
      },
      messageId: {
        required: true,
        schema: {
          kind: "string",
          minLength: 1,
        },
      },
      messageIds: {
        required: true,
        schema: {
          kind: "array",
          items: {
            kind: "string",
          },
        },
      },
      toolCalls: {
        required: true,
        schema: {
          kind: "array",
          items: {
            kind: "object",
            properties: {},
            additionalProperties: true,
          },
        },
      },
      finishReason: {
        required: false,
        schema: {
          kind: "union",
          options: [
            {
              kind: "string",
            },
            {
              kind: "null",
            },
          ],
        },
      },
    },
    additionalProperties: false,
  },
  ChatSendPayload: {
    kind: "object",
    properties: {
      text: {
        required: true,
        schema: {
          kind: "string",
        },
      },
      attachments: {
        required: false,
        schema: {
          kind: "union",
          options: [
            {
              kind: "array",
              items: {
                kind: "object",
                properties: {},
                additionalProperties: true,
              },
            },
            {
              kind: "null",
            },
          ],
        },
      },
    },
    additionalProperties: false,
  },
  EmotionState: {
    kind: "object",
    properties: {
      valence: {
        required: true,
        schema: {
          kind: "number",
        },
      },
      arousal: {
        required: true,
        schema: {
          kind: "number",
        },
      },
      energy: {
        required: true,
        schema: {
          kind: "number",
        },
      },
      closeness: {
        required: true,
        schema: {
          kind: "number",
        },
      },
      moodLabel: {
        required: true,
        schema: {
          kind: "string",
        },
      },
    },
    additionalProperties: false,
  },
  EmotionUpdatePayload: {
    kind: "object",
    properties: {
      state: {
        required: true,
        schema: {
          kind: "ref",
          target: "EmotionState",
        },
      },
      feeling: {
        required: true,
        schema: {
          kind: "ref",
          target: "Feeling",
        },
      },
    },
    additionalProperties: false,
  },
  ErrorCode: {
    kind: "enum",
    values: [
      "protocol_error",
      "unknown_message",
      "model_unavailable",
      "tool_timeout",
      "cancelled",
      "internal_error",
      "not_found",
      "invalid_settings",
      "storage_error",
    ],
  },
  ErrorPayload: {
    kind: "object",
    properties: {
      code: {
        required: true,
        schema: {
          kind: "ref",
          target: "ErrorCode",
        },
      },
      message: {
        required: true,
        schema: {
          kind: "string",
        },
      },
      retryable: {
        required: true,
        schema: {
          kind: "boolean",
        },
      },
    },
    additionalProperties: false,
  },
  Feeling: {
    kind: "object",
    properties: {
      emotion: {
        required: true,
        schema: {
          kind: "string",
          minLength: 1,
        },
      },
      trust: {
        required: true,
        schema: {
          kind: "number",
          minimum: 0,
          maximum: 1,
        },
      },
      attachment: {
        required: true,
        schema: {
          kind: "number",
          minimum: 0,
          maximum: 1,
        },
      },
      security: {
        required: true,
        schema: {
          kind: "number",
          minimum: 0,
          maximum: 1,
        },
      },
      connection: {
        required: true,
        schema: {
          kind: "number",
          minimum: 0,
          maximum: 1,
        },
      },
    },
    additionalProperties: false,
  },
  MemoryDebugPayload: {
    kind: "object",
    properties: {
      injectedIds: {
        required: true,
        schema: {
          kind: "array",
          items: {
            kind: "string",
          },
        },
      },
      suppressedIds: {
        required: true,
        schema: {
          kind: "array",
          items: {
            kind: "string",
          },
        },
      },
      budget: {
        required: true,
        schema: {
          kind: "object",
          properties: {},
          additionalProperties: true,
        },
      },
    },
    additionalProperties: false,
  },
  MemoryDeletePayload: {
    kind: "object",
    properties: {},
    additionalProperties: true,
  },
  MemoryExportPayload: {
    kind: "object",
    properties: {},
    additionalProperties: true,
  },
  MemoryListPayload: {
    kind: "object",
    properties: {},
    additionalProperties: true,
  },
  SessionOpenPayload: {
    kind: "object",
    properties: {
      characterId: {
        required: true,
        schema: {
          kind: "string",
          minLength: 1,
        },
      },
      contextWindowTokens: {
        required: true,
        schema: {
          kind: "integer",
          exclusiveMinimum: 0,
        },
      },
    },
    additionalProperties: false,
  },
  SettingsGetPayload: {
    kind: "object",
    properties: {},
    additionalProperties: false,
  },
  SettingsPatchPayload: {
    kind: "object",
    properties: {},
    additionalProperties: true,
  },
  ToolStatusPayload: {
    kind: "object",
    properties: {
      turnId: {
        required: true,
        schema: {
          kind: "string",
          minLength: 1,
        },
      },
      tool: {
        required: true,
        schema: {
          kind: "string",
          minLength: 1,
        },
      },
      state: {
        required: true,
        schema: {
          kind: "string",
          minLength: 1,
        },
      },
    },
    additionalProperties: false,
  },
  WorldSnapshotPayload: {
    kind: "object",
    properties: {},
    additionalProperties: true,
  },
};

/** 每条消息的信封与载荷校验描述，顺序与 schema 根 oneOf 一致。 */
export const PROTOCOL_MESSAGES: readonly ProtocolMessageSpec[] = [
  {
    type: "session.open",
    direction: "clientToServer",
    payload: {
      kind: "ref",
      target: "SessionOpenPayload",
    },
    envelopeKeys: ["payload", "type"],
    envelopeRequired: ["payload", "type"],
    envelopeAdditionalProperties: false,
  },
  {
    type: "chat.send",
    direction: "clientToServer",
    payload: {
      kind: "ref",
      target: "ChatSendPayload",
    },
    envelopeKeys: ["payload", "type"],
    envelopeRequired: ["payload", "type"],
    envelopeAdditionalProperties: false,
  },
  {
    type: "chat.cancel",
    direction: "clientToServer",
    payload: {
      kind: "ref",
      target: "ChatCancelPayload",
    },
    envelopeKeys: ["payload", "type"],
    envelopeRequired: ["payload", "type"],
    envelopeAdditionalProperties: false,
  },
  {
    type: "action.done",
    direction: "clientToServer",
    payload: {
      kind: "ref",
      target: "ActionDonePayload",
    },
    envelopeKeys: ["payload", "type"],
    envelopeRequired: ["payload", "type"],
    envelopeAdditionalProperties: false,
  },
  {
    type: "memory.list",
    direction: "clientToServer",
    payload: {
      kind: "ref",
      target: "MemoryListPayload",
    },
    envelopeKeys: ["payload", "type"],
    envelopeRequired: ["payload", "type"],
    envelopeAdditionalProperties: false,
  },
  {
    type: "memory.delete",
    direction: "clientToServer",
    payload: {
      kind: "ref",
      target: "MemoryDeletePayload",
    },
    envelopeKeys: ["payload", "type"],
    envelopeRequired: ["payload", "type"],
    envelopeAdditionalProperties: false,
  },
  {
    type: "memory.export",
    direction: "clientToServer",
    payload: {
      kind: "ref",
      target: "MemoryExportPayload",
    },
    envelopeKeys: ["payload", "type"],
    envelopeRequired: ["payload", "type"],
    envelopeAdditionalProperties: false,
  },
  {
    type: "settings.get",
    direction: "clientToServer",
    payload: {
      kind: "ref",
      target: "SettingsGetPayload",
    },
    envelopeKeys: ["payload", "type"],
    envelopeRequired: ["payload", "type"],
    envelopeAdditionalProperties: false,
  },
  {
    type: "settings.patch",
    direction: "clientToServer",
    payload: {
      kind: "ref",
      target: "SettingsPatchPayload",
    },
    envelopeKeys: ["payload", "type"],
    envelopeRequired: ["payload", "type"],
    envelopeAdditionalProperties: false,
  },
  {
    type: "chat.accepted",
    direction: "serverToClient",
    payload: {
      kind: "ref",
      target: "ChatAcceptedPayload",
    },
    envelopeKeys: ["payload", "type"],
    envelopeRequired: ["payload", "type"],
    envelopeAdditionalProperties: false,
  },
  {
    type: "chat.delta",
    direction: "serverToClient",
    payload: {
      kind: "ref",
      target: "ChatDeltaPayload",
    },
    envelopeKeys: ["payload", "type"],
    envelopeRequired: ["payload", "type"],
    envelopeAdditionalProperties: false,
  },
  {
    type: "chat.done",
    direction: "serverToClient",
    payload: {
      kind: "ref",
      target: "ChatDonePayload",
    },
    envelopeKeys: ["payload", "type"],
    envelopeRequired: ["payload", "type"],
    envelopeAdditionalProperties: false,
  },
  {
    type: "tool.status",
    direction: "serverToClient",
    payload: {
      kind: "ref",
      target: "ToolStatusPayload",
    },
    envelopeKeys: ["payload", "type"],
    envelopeRequired: ["payload", "type"],
    envelopeAdditionalProperties: false,
  },
  {
    type: "emotion.update",
    direction: "serverToClient",
    payload: {
      kind: "ref",
      target: "EmotionUpdatePayload",
    },
    envelopeKeys: ["payload", "type"],
    envelopeRequired: ["payload", "type"],
    envelopeAdditionalProperties: false,
  },
  {
    type: "memory.debug",
    direction: "serverToClient",
    payload: {
      kind: "ref",
      target: "MemoryDebugPayload",
    },
    envelopeKeys: ["payload", "type"],
    envelopeRequired: ["payload", "type"],
    envelopeAdditionalProperties: false,
  },
  {
    type: "world.snapshot",
    direction: "serverToClient",
    payload: {
      kind: "ref",
      target: "WorldSnapshotPayload",
    },
    envelopeKeys: ["payload", "type"],
    envelopeRequired: ["payload", "type"],
    envelopeAdditionalProperties: false,
  },
  {
    type: "action.start",
    direction: "serverToClient",
    payload: {
      kind: "ref",
      target: "ActionStartPayload",
    },
    envelopeKeys: ["payload", "type"],
    envelopeRequired: ["payload", "type"],
    envelopeAdditionalProperties: false,
  },
  {
    type: "error",
    direction: "serverToClient",
    payload: {
      kind: "ref",
      target: "ErrorPayload",
    },
    envelopeKeys: ["payload", "type"],
    envelopeRequired: ["payload", "type"],
    envelopeAdditionalProperties: false,
  },
];
