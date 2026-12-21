/**
 * 角色舞台入口（App 唯一引用的门面）。
 *
 * 当前是临时实现：网页原生分层待机 `character/chengyin/ChengyinSpriteStage`。
 * 这里读取 appStore.mood 与 chatStore 的“正在流式出字”信号，映射成 expression/speaking。
 * 以后替换为官方 Live2D 时只改这个文件的 import/映射；清掉临时实现时删
 * `src/character/chengyin/` 与 `public/character/chengyin/` 即可。
 */
import ChengyinSpriteStage from "../character/chengyin/ChengyinSpriteStage";
import { useAppStore } from "../store/appStore";
import { useChatStore } from "../store/chatStore";

export default function CharacterStage() {
  const mood = useAppStore((state) => state.mood);
  // 只在助手已经真的开始出字时张嘴：等待首字/工具调用期间没有 streaming 文本，不张嘴。
  const speaking = useChatStore((state) =>
    state.messages.some(
      (message) =>
        message.role === "assistant" && message.status === "streaming" && message.text.length > 0,
    ),
  );

  return <ChengyinSpriteStage expression={mood} speaking={speaking} />;
}
