"""M5-2 PersonModel：六维核心状态 + feeling 投影规则 + SQLite 持久化 + 关系历史。

六维：trust / attachment / familiarity / loss / significance / boundary_comfort。
规则（写死常量，后续可配）：
- trust / attachment：沿用 M5-1 的情绪分族增量，单次 ±0.05 封顶；
- familiarity：每次交互 κ·(1−familiarity)，κ=0.01（只增）；
- loss：每轮 ×0.98 衰减，sad/fear/anger 给一个很小的 miss 信号；
- significance：向 (attachment + connection)/2 做 EMA，λ=0.02；
- boundary_comfort：向 feeling.security 做 EMA，λ=0.02。
所有结果夹到 [0,1] 并 round 4 位；每次 apply 另写 person_history 审计快照。
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from memory.db import Database
from protocol import Feeling

DEFAULT_DIMENSION = 0.3
DEFAULT_FAMILIARITY = 0.3
DEFAULT_LOSS = 0.0
DEFAULT_SIGNIFICANCE = 0.3
DEFAULT_BOUNDARY_COMFORT = 0.5
MAX_STEP = 0.05

PERSON_FIELDS: tuple[str, ...] = (
    "trust",
    "attachment",
    "familiarity",
    "loss",
    "significance",
    "boundary_comfort",
)

_FAMILIARITY_GAIN = 0.01
_LOSS_DECAY = 0.98
_LOSS_SIGNALS: dict[str, float] = {"sad": 0.012, "fear": 0.008, "anger": 0.004}
_SIGNIFICANCE_RATE = 0.02
_BOUNDARY_RATE = 0.02


def _clamp(value: float) -> float:
    return max(0.0, min(1.0, value))


@dataclass(frozen=True, slots=True)
class PersonState:
    trust: float = DEFAULT_DIMENSION
    attachment: float = DEFAULT_DIMENSION
    familiarity: float = DEFAULT_FAMILIARITY
    loss: float = DEFAULT_LOSS
    significance: float = DEFAULT_SIGNIFICANCE
    boundary_comfort: float = DEFAULT_BOUNDARY_COMFORT

    def __post_init__(self) -> None:
        for name in PERSON_FIELDS:
            if not 0.0 <= getattr(self, name) <= 1.0:
                raise ValueError(f"{name} 必须在 0–1 之间")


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
        "安心",
        "踏实",
        "暖",
        "感动",
        "释然",
        "轻松",
        "被理解",
        "被接住",
        "期待",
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
    """把模型自评的情绪标签归到固定几类；识别不了就当 neutral（trust/attach 不改）。"""
    label = emotion.strip().lower()
    for family, words in _EMOTION_WORDS.items():
        if any(word in label for word in words):
            return family
    return "neutral"


def _step(current: float, raw_target: float) -> float:
    return round(_clamp(current + max(-MAX_STEP, min(MAX_STEP, raw_target - current))), 4)


def project_feeling(state: PersonState, feeling: Feeling) -> PersonState:
    """本轮 feeling → 六维 PersonState 增量（小步长、封顶、夹紧）。"""
    family = emotion_family(feeling.emotion)
    base_trust, base_attach = _BASE_DELTAS[family]
    intensity = _clamp(
        (feeling.trust + feeling.attachment + feeling.security + feeling.connection) / 4.0
    )
    scale = 0.5 + 0.5 * intensity
    delta_trust = max(-MAX_STEP, min(MAX_STEP, base_trust * scale))
    delta_attach = max(-MAX_STEP, min(MAX_STEP, base_attach * scale))

    familiarity_target = state.familiarity + _FAMILIARITY_GAIN * (1.0 - state.familiarity)
    loss_target = state.loss * _LOSS_DECAY + _LOSS_SIGNALS.get(family, 0.0) * scale
    significance_target = _clamp((feeling.attachment + feeling.connection) / 2.0)
    significance = _step(
        state.significance,
        state.significance + _SIGNIFICANCE_RATE * (significance_target - state.significance),
    )
    boundary = _step(
        state.boundary_comfort,
        state.boundary_comfort + _BOUNDARY_RATE * (feeling.security - state.boundary_comfort),
    )
    return PersonState(
        trust=round(_clamp(state.trust + delta_trust), 4),
        attachment=round(_clamp(state.attachment + delta_attach), 4),
        familiarity=round(_clamp(familiarity_target), 4),
        loss=_step(state.loss, loss_target),
        significance=significance,
        boundary_comfort=boundary,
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
    """单角色（按 session_id）的六维 PersonModel 持久化；每个进程一个实例。"""

    def __init__(self, database: Database) -> None:
        self._database = database

    def get(self, session_id: str) -> PersonState:
        connection = self._database.connect()
        try:
            row = connection.execute(
                "SELECT trust, attachment, familiarity, loss, significance, boundary_comfort "
                "FROM person_state WHERE session_id = ?",
                (session_id,),
            ).fetchone()
        finally:
            connection.close()
        if row is None:
            return PersonState()
        return PersonState(
            trust=float(row["trust"]),
            attachment=float(row["attachment"]),
            familiarity=float(row["familiarity"]),
            loss=float(row["loss"]),
            significance=float(row["significance"]),
            boundary_comfort=float(row["boundary_comfort"]),
        )

    def apply(self, session_id: str, feeling: Feeling) -> PersonState:
        current = self.get(session_id)
        updated = project_feeling(current, feeling)
        now = datetime.now(UTC).isoformat(timespec="seconds")
        connection = self._database.connect()
        try:
            with connection:
                connection.execute(
                    "INSERT INTO person_state(session_id, trust, attachment, familiarity, loss, "
                    "significance, boundary_comfort, updated_at) VALUES(?, ?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(session_id) DO UPDATE SET trust = excluded.trust, "
                    "attachment = excluded.attachment, familiarity = excluded.familiarity, "
                    "loss = excluded.loss, significance = excluded.significance, "
                    "boundary_comfort = excluded.boundary_comfort, "
                    "updated_at = excluded.updated_at",
                    (
                        session_id,
                        updated.trust,
                        updated.attachment,
                        updated.familiarity,
                        updated.loss,
                        updated.significance,
                        updated.boundary_comfort,
                        now,
                    ),
                )
                connection.execute(
                    "INSERT INTO person_history(session_id, trust, attachment, familiarity, loss, "
                    "significance, boundary_comfort, cause, created_at) "
                    "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        session_id,
                        updated.trust,
                        updated.attachment,
                        updated.familiarity,
                        updated.loss,
                        updated.significance,
                        updated.boundary_comfort,
                        feeling.emotion[:80],
                        now,
                    ),
                )
        finally:
            connection.close()
        return updated

    def history(self, session_id: str, limit: int = 50) -> list[dict[str, Any]]:
        """审计快照（最新在前）；仅追加不更新。"""
        connection = self._database.connect()
        try:
            rows = connection.execute(
                "SELECT * FROM person_history WHERE session_id = ? ORDER BY id DESC LIMIT ?",
                (session_id, max(1, min(limit, 500))),
            ).fetchall()
        finally:
            connection.close()
        return [dict(row) for row in rows]
