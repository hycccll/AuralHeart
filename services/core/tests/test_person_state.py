"""M5-1 PersonState：默认值、feeling 投影规则、钳制、SQLite 持久化与 session 隔离。"""

from __future__ import annotations

from pathlib import Path

import pytest

from emotion.person import (
    DEFAULT_DIMENSION,
    MAX_STEP,
    PersonState,
    PersonStore,
    emotion_family,
    emotion_state_fields,
    project_feeling,
)
from memory.db import Database
from protocol import Feeling


def _feeling(emotion: str = "joy", **overrides: float) -> Feeling:
    values: dict[str, object] = {
        "emotion": emotion,
        "trust": 0.8,
        "attachment": 0.7,
        "security": 0.6,
        "connection": 0.9,
    }
    values.update(overrides)
    return Feeling(**values)  # type: ignore[arg-type]


def test_default_state_and_validation() -> None:
    assert PersonState() == PersonState(trust=DEFAULT_DIMENSION, attachment=DEFAULT_DIMENSION)
    assert PersonState().familiarity == pytest.approx(0.3)
    assert PersonState().loss == 0.0
    assert PersonState().significance == pytest.approx(0.3)
    assert PersonState().boundary_comfort == pytest.approx(0.5)
    with pytest.raises(ValueError):
        PersonState(trust=1.1)
    with pytest.raises(ValueError):
        PersonState(attachment=-0.01)


def test_emotion_family_accepts_english_and_chinese() -> None:
    assert emotion_family("joy") == "positive"
    assert emotion_family("特别开心") == "positive"
    assert emotion_family("有点难过") == "sad"
    assert emotion_family("焦虑") == "fear"
    assert emotion_family("心里有点紧张，但也很安心") == "positive"
    assert emotion_family("听到这句话，心里暖暖的也很踏实") == "positive"
    assert emotion_family("???") == "neutral"


def test_positive_feeling_raises_trust_and_attachment() -> None:
    before = PersonState()
    after = project_feeling(before, _feeling("joy"))

    assert after.trust > before.trust
    assert after.attachment > before.attachment
    assert after.trust - before.trust <= MAX_STEP
    assert after.trust == pytest.approx(0.3175)


def test_anger_lowers_trust_and_sadness_raises_attachment_only() -> None:
    calm_state = PersonState(trust=0.5, attachment=0.4)
    angry = project_feeling(
        calm_state, _feeling("anger", attachment=0.4, security=0.3, connection=0.4)
    )
    assert angry.trust < calm_state.trust
    assert angry.attachment == calm_state.attachment

    sad = project_feeling(calm_state, _feeling("sadness"))
    assert sad.trust == calm_state.trust
    assert sad.attachment > calm_state.attachment


def test_step_never_exceeds_cap_and_values_stay_clamped() -> None:
    after = project_feeling(PersonState(trust=0.99, attachment=0.01), _feeling("joy"))
    assert after.trust <= 1.0
    assert abs(after.trust - 0.99) <= MAX_STEP
    assert after.attachment <= 1.0

    lowest = project_feeling(PersonState(trust=0.0, attachment=0.0), _feeling("anger"))
    assert lowest.trust == 0.0
    unknown = project_feeling(after, _feeling("unknown-emotion"))
    assert unknown.trust == after.trust
    assert unknown.attachment == after.attachment


def test_emotion_state_fields_are_protocol_values() -> None:
    fields = emotion_state_fields(_feeling("joy"))
    assert fields == {
        "valence": 0.7,
        "arousal": 0.7,
        "energy": 0.9,
        "closeness": 0.8,
        "moodLabel": "joy",
    }


def test_six_dimension_rules_cover_familiarity_loss_ema_fields() -> None:
    before = PersonState(loss=0.2)
    joyful = project_feeling(before, _feeling("joy"))
    assert joyful.familiarity > before.familiarity
    assert joyful.loss < before.loss  # 正向轮：loss 按 0.98 衰减
    assert joyful.significance > before.significance
    assert joyful.boundary_comfort > before.boundary_comfort

    sad = project_feeling(PersonState(loss=0.2), _feeling("sadness"))
    assert sad.loss > 0.2  # sad 的 miss 信号压过衰减
    assert sad.familiarity > PersonState().familiarity
    assert all(
        0.0 <= value <= 1.0
        for value in (
            joyful.trust,
            joyful.attachment,
            joyful.familiarity,
            joyful.loss,
            joyful.significance,
            joyful.boundary_comfort,
        )
    )


def test_store_persists_and_survives_restart(tmp_path: Path) -> None:
    db = Database(tmp_path / "person.db")
    store = PersonStore(db)
    assert store.get("s1") == PersonState()

    updated = store.apply("s1", _feeling("joy"))
    restarted = PersonStore(Database(tmp_path / "person.db"))
    assert restarted.get("s1") == updated
    assert restarted.get("s1").trust > DEFAULT_DIMENSION
    assert restarted.get("s2") == PersonState()


def test_store_history_appends_audit_snapshots(tmp_path: Path) -> None:
    db = Database(tmp_path / "person.db")
    store = PersonStore(db)
    first = store.apply("s1", _feeling("joy"))
    second = store.apply("s1", _feeling("sadness"))
    history = store.history("s1", limit=10)
    assert len(history) == 2
    assert history[0]["trust"] == second.trust
    assert history[0]["attachment"] == second.attachment
    assert history[1]["trust"] == first.trust
    assert history[0]["cause"] == "sadness"
    assert store.history("s2") == []
