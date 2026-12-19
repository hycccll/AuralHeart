"""M5-1 最小 PersonModel：trust / attachment 两维 + feeling 投影规则 + SQLite 持久化。

规则版本（不接模型之外的东西）：
- feeling.emotion 归为 positive / trust / sad / anger / fear / curious / calm / neutral；
- 每类有基础增量（例如 joy：trust +0.02、attachment +0.02；anger：trust −0.03）；
- 以本轮四分量的均值作 intensity，按 (0.5 + 0.5·intensity) 缩放；
- 单次增量上限 ±0.05，结果夹到 [0,1] 并 round 4 位。
这不是最终六维 PersonModel；只实现 M5-1 的「情绪→语气」最小闭环。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from memory.db import Database
from protocol import Feeling

DEFAULT_DIMENSION = 0.3
MAX_STEP = 0.05


def _clamp(value: float) -> float:
    return max(0.0, min(1.0, value))


@dataclass(frozen=True, slots=True)
class PersonState:
    trust: float = DEFAULT_DIMENSION
    attachment: float = DEFAULT_DIMENSION

    def __post_init__(self) -> None:
        if not 0.0 <= self.trust <= 1.0 or not 0.0 <= self.attachment <= 1.0:
            raise ValueError("trust / attachment 必须在 0–1 之间")


_EMOTION_WORDS: dict[str, tuple[str, ...]] = {
    "positive": (
        "joy",
        "happy",
        "grateful",
        "gratitude",
        "thank",
        "warm",
        "delight",
        "excited",
        "relief",
        "love",
        "开心",
        "高兴",
        "喜悦",
        "愉快",
        "温暖",
        "感谢",
        "喜欢",
        "幸福",
        "满足",
        "欣慰",
    ),
    "trust": ("trust", "信任", "信赖", "依赖", "亲近"),
    "sad": (
        "sad",
        "sorrow",
        "grief",
        "lonely",
        "loneliness",
        "难过",
        "伤心",
        "悲伤",
        "孤独",
        "委屈",
        "失落",
        "沮丧",
    ),
    "anger": (
        "anger",
        "angry",
        "mad",
        "frustrat",
        "annoy",
        "生气",
        "愤怒",
        "恼火",
        "烦躁",
        "不满",
        "讨厌",
    ),
    "fear": (
        "fear",
        "anxious",
        "anxiety",
        "nervous",
        "worried",
        "焦虑",
        "紧张",
        "害怕",
        "担心",
        "不安",
    ),
    "curious": ("curious", "curiosity", "interest", "好奇", "兴趣", "探索"),
    "calm": ("calm", "neutral", "peace", "serene", "平静", "中性", "放松", "淡然"),
}
_BASE_DELTAS: dict[str, tuple[float, float]] = {
    "positive": (0.02, 0.02),
    "trust": (0.02, 0.005),
    "sad": (0.0, 0.01),
    "anger": (-0.03, 0.0),
    "fear": (-0.01, 0.0),
    "curious": (0.005, 0.005),
    "calm": (0.005, 0.002),
    "neutral": (0.0, 0.0),
}


def emotion_family(emotion: str) -> str:
    """把模型自评的情绪标签归到固定几类；识别不了就当 neutral（不改状态）。"""
    label = emotion.strip().lower()
    for family, words in _EMOTION_WORDS.items():
        if any(word in label for word in words):
            return family
    return "neutral"


def project_feeling(state: PersonState, feeling: Feeling) -> PersonState:
    """本轮 feeling → PersonState 增量（规则、低权重、单步封顶）。"""
    base_trust, base_attach = _BASE_DELTAS[emotion_family(feeling.emotion)]
    intensity = _clamp(
        (feeling.trust + feeling.attachment + feeling.security + feeling.connection) / 4.0
    )
    scale = 0.5 + 0.5 * intensity
    delta_trust = max(-MAX_STEP, min(MAX_STEP, base_trust * scale))
    delta_attach = max(-MAX_STEP, min(MAX_STEP, base_attach * scale))
    return PersonState(
        trust=round(_clamp(state.trust + delta_trust), 4),
        attachment=round(_clamp(state.attachment + delta_attach), 4),
    )


def emotion_state_fields(feeling: Feeling) -> dict[str, Any]:
    """按协议 EmotionState 的五个字段给当轮快照（不另建情绪状态表）。"""
    return {
        "valence": round(_clamp((feeling.trust + feeling.security) / 2.0), 4),
        "arousal": round(_clamp(feeling.attachment), 4),
        "energy": round(_clamp(feeling.connection), 4),
        "closeness": round(_clamp((feeling.attachment + feeling.connection) / 2.0), 4),
        "moodLabel": feeling.emotion,
    }


class PersonStore:
    """单角色（按 session_id）的 trust/attachment 持久化；每个进程一个实例。"""

    def __init__(self, database: Database) -> None:
        self._database = database

    def get(self, session_id: str) -> PersonState:
        connection = self._database.connect()
        try:
            row = connection.execute(
                "SELECT trust, attachment FROM person_state WHERE session_id = ?",
                (session_id,),
            ).fetchone()
        finally:
            connection.close()
        if row is None:
            return PersonState()
        return PersonState(trust=float(row["trust"]), attachment=float(row["attachment"]))

    def apply(self, session_id: str, feeling: Feeling) -> PersonState:
        current = self.get(session_id)
        updated = project_feeling(current, feeling)
        now = datetime.now(UTC).isoformat(timespec="seconds")
        connection = self._database.connect()
        try:
            with connection:
                connection.execute(
                    "INSERT INTO person_state(session_id, trust, attachment, updated_at) "
                    "VALUES(?, ?, ?, ?) "
                    "ON CONFLICT(session_id) DO UPDATE SET trust = excluded.trust, "
                    "attachment = excluded.attachment, updated_at = excluded.updated_at",
                    (session_id, updated.trust, updated.attachment, now),
                )
        finally:
            connection.close()
        return updated
