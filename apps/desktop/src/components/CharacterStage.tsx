/**
 * 角色舞台入口（App 唯一引用的门面）。
 *
 * 当前是临时实现：网页原生分层待机 `character/chengyin/ChengyinSpriteStage`。
 * 以后替换为官方 Live2D 时只改这一行 import；清掉临时实现时删 `src/character/chengyin/`
 * 与 `public/character/chengyin/` 即可，App/ChatView/后端不需要改。
 */
import ChengyinSpriteStage from "../character/chengyin/ChengyinSpriteStage";

export default function CharacterStage() {
  return <ChengyinSpriteStage />;
}
