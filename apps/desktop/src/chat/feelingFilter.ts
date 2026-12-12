/**
 * feeling 块流式过滤器（F2 前端兜底，硬约束 §C-4）。
 *
 * 后端会在把文本推给前端前剥离 feeling 块；这里再兜一道：只要正文里出现
 * `<!--feeling`，就把它到下一个 `-->` 之间的内容全部丢掉，不显示在聊天区。
 *
 * 流式场景的两个坑由本类处理：
 * 1. **标记被 chunk 切开**：例如先收到 `"<!-"`、再收到 `"!--feeling…"`，
 *    所以缓冲区末尾若是标记前缀就先扣住不发；
 * 2. **块内容跨多帧**：开始标记已出现但 `-->` 还没到，后续内容一律吞掉，
 *    直到看到结束标记。
 *
 * 未闭合的块永远不显示（宁可不显示，也不能泄漏 feeling）；`finish()` 收尾时
 * 尚未输出的普通文本会正常返回，未闭合块则丢弃。
 */

const OPEN_MARKER = "<!--feeling";
const CLOSE_MARKER = "-->";
const OPEN_LOWER = OPEN_MARKER.toLowerCase();

/** 缓冲区末尾有多长是开始标记的前缀（用来扣住跨帧标记）。 */
function openMarkerHoldLength(text: string): number {
  const max = Math.min(text.length, OPEN_MARKER.length - 1);
  const lower = text.toLowerCase();
  for (let length = max; length > 0; length -= 1) {
    if (lower.endsWith(OPEN_LOWER.slice(0, length))) {
      return length;
    }
  }
  return 0;
}

/** 块内缓冲区末尾有多长可能是结束标记 `-->` 的前缀。 */
function closeMarkerHoldLength(text: string): number {
  const max = Math.min(text.length, CLOSE_MARKER.length - 1);
  for (let length = max; length > 0; length -= 1) {
    if (text.endsWith(CLOSE_MARKER.slice(0, length))) {
      return length;
    }
  }
  return 0;
}

export class FeelingBlockFilter {
  private buffer = "";
  private inBlock = false;

  /** 送入一段增量，返回可以显示的文本（可能为空串）。 */
  push(chunk: string): string {
    if (chunk.length === 0) {
      return "";
    }
    this.buffer += chunk;
    return this.drain();
  }

  /** 本轮结束：返回缓冲区剩余可见文本；未闭合的 feeling 块直接丢弃。 */
  finish(): string {
    if (this.inBlock) {
      this.reset();
      return "";
    }
    const rest = this.buffer;
    this.buffer = "";
    return rest;
  }

  /** 丢弃全部未输出内容（取消 / 断线时调用）。 */
  reset(): void {
    this.buffer = "";
    this.inBlock = false;
  }

  /** 是否还有未输出内容；调试与断言用。 */
  get hasPending(): boolean {
    return this.inBlock || this.buffer.length > 0;
  }

  private drain(): string {
    let visible = "";
    for (;;) {
      if (this.inBlock) {
        const end = this.buffer.indexOf(CLOSE_MARKER);
        if (end < 0) {
          // 扣住可能是 `-->` 前缀的尾巴，其余整段吞掉。
          const hold = closeMarkerHoldLength(this.buffer);
          this.buffer = this.buffer.slice(this.buffer.length - hold);
          return visible;
        }
        this.buffer = this.buffer.slice(end + CLOSE_MARKER.length);
        this.inBlock = false;
        continue;
      }

      const start = this.buffer.toLowerCase().indexOf(OPEN_LOWER);
      if (start >= 0) {
        visible += this.buffer.slice(0, start);
        this.buffer = this.buffer.slice(start + OPEN_MARKER.length);
        this.inBlock = true;
        continue;
      }

      const hold = openMarkerHoldLength(this.buffer);
      visible += this.buffer.slice(0, this.buffer.length - hold);
      this.buffer = this.buffer.slice(this.buffer.length - hold);
      return visible;
    }
  }
}

/** 一次性剥离（用于整段文本，如 chat.done 的兜底路径）。 */
export function stripFeelingBlocks(text: string): string {
  const filter = new FeelingBlockFilter();
  return filter.push(text) + filter.finish();
}
