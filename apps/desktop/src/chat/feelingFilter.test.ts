import { describe, expect, it } from "vitest";

import { FeelingBlockFilter, stripFeelingBlocks } from "./feelingFilter";

/** 模拟流式：按给定切片逐段喂入，拼出最终可见文本。 */
function streamThrough(chunks: string[]): string {
  const filter = new FeelingBlockFilter();
  return chunks.map((chunk) => filter.push(chunk)).join("") + filter.finish();
}

describe("FeelingBlockFilter", () => {
  it("普通文本原样逐帧输出", () => {
    const filter = new FeelingBlockFilter();
    expect(filter.push("今天")).toBe("今天");
    expect(filter.push("有点累")).toBe("有点累");
    expect(filter.finish()).toBe("");
  });

  it("剥离单帧内完整的 feeling 块", () => {
    const text = '我在听。\n<!--feeling {"emotion":"calm"} -->\n晚安。';
    expect(stripFeelingBlocks(text)).toBe("我在听。\n\n晚安。");
  });

  it("块内容跨帧时不显示，结束后恢复输出", () => {
    expect(streamThrough(["你好", "<!--feeling", ' {"trust":0.8}', " -->", "，继续"])).toBe(
      "你好，继续",
    );
  });

  it("开始标记被切成两帧也不泄漏", () => {
    expect(streamThrough(["先说到这里", "<!-", '-feeling {"x":1} -->', "好了"])).toBe(
      "先说到这里好了",
    );
  });

  it("结束标记被切开时也能正确收尾", () => {
    expect(streamThrough(["a<!--feeling data--", ">b"])).toBe("ab");
  });

  it("结束标记前的 -- 也不会误输出", () => {
    expect(streamThrough(['a<!--feeling {"x":1} --', ">b"])).toBe("ab");
  });

  it("多个 feeling 块全部剥离", () => {
    expect(streamThrough(["x<!--feeling 1 -->y<!--feeling 2 -->z"])).toBe("xyz");
  });

  it("大小写混写的标记同样过滤（契约是正文字面量）", () => {
    expect(streamThrough(['a<!--Feeling {"x":1} -->b'])).toBe("ab");
  });

  it("未闭合的块在 finish 时丢弃，不泄漏", () => {
    const filter = new FeelingBlockFilter();
    expect(filter.push('正文<!--feeling {"emotion":"sad"}')).toBe("正文");
    expect(filter.finish()).toBe("");
    expect(filter.hasPending).toBe(false);
  });

  it("finish 会吐出被扣住的普通文本（例如孤立的 <!-）", () => {
    const filter = new FeelingBlockFilter();
    expect(filter.push("结尾<!-")).toBe("结尾");
    expect(filter.finish()).toBe("<!-");
  });

  it("reset 丢弃未输出内容，后续可复用", () => {
    const filter = new FeelingBlockFilter();
    filter.push("a<!--feeling still open");
    filter.reset();
    expect(filter.hasPending).toBe(false);
    expect(filter.push("新文本")).toBe("新文本");
  });
});
