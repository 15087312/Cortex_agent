"""Phase 3 单元测试：统一敏感配置出口 (/setup/sensitive/*)、脱敏、鉴权、回滚、幂等与系统权限封装。"""
from __future__ import annotations

import io
import json
import sys
import wave
from unittest.mock import AsyncMock, MagicMock

import numpy as np
import pytest
from fastapi.testclient import TestClient


def _make_wav(freq: float = 200.0, duration: float = 1.5, sr: int = 16000) -> bytes:
    t = np.linspace(0.0, duration, int(sr * duration), endpoint=False, dtype=np.float32)
    sig = (0.6 * np.sin(2 * np.pi * freq * t) + 0.3 * np.sin(2 * np.pi * freq * 2 * t)) * 0.4
    pcm = (np.clip(sig, -1.0, 1.0) * 32767).astype(np.int16).tobytes()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm)
    return buf.getvalue()


def _make_silent_wav(duration: float = 1.5, sr: int = 16000) -> bytes:
    pcm = np.zeros(int(sr * duration), dtype=np.int16).tobytes()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm)
    return buf.getvalue()


@pytest.fixture
def isolated_env(tmp_path, monkeypatch):
    """隔离 settings.json、pet.db、speaker_profiles、state/audit 文件。"""
    from config.settings import settings
    from infra.data_process.core import speaker_classifier as sc_mod
    from modules.desktop_pet.store import PetStore
    from modules.management import sensitive_setup as ss_mod

    settings_path = tmp_path / "settings.json"
    settings_path.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(settings, "_USER_CONFIG_PATH", settings_path)
    monkeypatch.setattr(settings, "LARGE_MODEL_API_KEY", "")
    monkeypatch.setattr(settings, "LARGE_MODEL_API_URL", "")
    monkeypatch.setattr(settings, "LARGE_MODEL_NAME", "")
    monkeypatch.setattr(settings, "VOICEPRINT_ENABLED", False)
    monkeypatch.setattr(settings, "VOICEPRINT_THRESHOLD", 0.75)

    store = PetStore(db_path=str(tmp_path / "pet.db"))
    monkeypatch.setattr(PetStore, "_instance", store)
    monkeypatch.setattr(PetStore, "get_instance", classmethod(lambda cls: store))

    clf = sc_mod.SpeakerClassifier(data_dir=str(tmp_path / "speakers"))
    clf.encoder = sc_mod._AcousticSpeakerEncoder()
    clf.backend = "acoustic_mfcc"
    clf._initialized = True
    monkeypatch.setattr(sc_mod, "_default_classifier", clf)
    monkeypatch.setattr(sc_mod, "get_default_classifier", AsyncMock(return_value=clf))

    state_file = tmp_path / "sensitive_setup_state.json"
    audit_file = tmp_path / "sensitive_setup_audit.jsonl"
    monkeypatch.setattr(ss_mod, "_state_file_path", lambda: state_file)
    monkeypatch.setattr(ss_mod, "_audit_file_path", lambda: audit_file)
    ss_mod._idempotency_cache.clear()

    return {
        "tmp_path": tmp_path,
        "settings": settings,
        "settings_path": settings_path,
        "store": store,
        "clf": clf,
        "state_file": state_file,
        "audit_file": audit_file,
    }


def test_sensitive_setup_status_masks_keys_and_never_leaks_plaintext(isolated_env, monkeypatch):
    from modules.management import sensitive_setup as ss_mod

    monkeypatch.setattr(isolated_env["settings"], "LARGE_MODEL_API_KEY", "sk-super-secret-9988")
    isolated_env["store"].update_config({"api_key": "sk-pet-secret-4321"})

    st = ss_mod.get_sensitive_setup_status()
    raw_dump = json.dumps(st, ensure_ascii=False)
    assert "sk-super-secret-9988" not in raw_dump
    assert "sk-pet-secret-4321" not in raw_dump
    assert st["models"]["large"]["configured"] is True
    assert st["models"]["large"]["key_last4"] == "9988"
    assert st["pet"]["configured"] is True
    assert st["pet"]["key_last4"] == "4321"
    assert st["voice"]["owner_configured"] is False
    assert st["voice"]["always_on_allowed"] is False


@pytest.mark.asyncio
async def test_apply_full_batch_idempotency_and_clear_semantics(isolated_env):
    from modules.management import sensitive_setup as ss_mod

    samples = [_make_wav(190.0), _make_wav(191.0), _make_wav(189.0)]
    payload = {
        "models": {
            "large": {
                "api_key": {"set": "sk-large-secret-abcd"},
                "api_url": "https://api.example.com/v1",
                "model": "gpt-4o",
            }
        },
        "pet": {
            "api_key": {"set": "sk-pet-secret-efgh"},
            "api_url": "https://api.deepseek.com",
            "model": "deepseek-chat",
        },
        "voice": {
            "owner_name": "主人",
            "voiceprint_enabled": True,
            "requested_mode": "always_on",
            "auto_speak": True,
        },
    }

    code, body = await ss_mod.apply_sensitive_setup(payload, owner_samples=samples, idempotency_key="idem-1")
    assert code == 200
    assert body["success"] is True
    assert "models.large" in body["applied"]
    assert "pet" in body["applied"]
    assert "voice.owner" in body["applied"]
    assert body["owner"]["configured"] is True
    assert body["voice"]["effective_mode"] == "always_on"

    # 幂等键重复提交直接返回缓存结果
    code2, body2 = await ss_mod.apply_sensitive_setup(payload, owner_samples=samples, idempotency_key="idem-1")
    assert code2 == 200 and body2 == body

    # 审计日志存在且绝不含明文密钥
    audit_text = isolated_env["audit_file"].read_text(encoding="utf-8")
    assert "sk-large-secret-abcd" not in audit_text
    assert "sk-pet-secret-efgh" not in audit_text
    assert "models.large" in audit_text

    # 显式 clear 语义清除 Key
    code3, body3 = await ss_mod.apply_sensitive_setup({"models": {"large": {"api_key": {"clear": True}}}})
    assert code3 == 200 and body3["success"] is True
    assert isolated_env["settings"].LARGE_MODEL_API_KEY == ""

    # 禁止 null 隐式清空
    code4, body4 = await ss_mod.apply_sensitive_setup({"models": {"large": {"api_key": None}}})
    assert code4 == 422 and body4["code"] == "VALIDATION_ERROR"


@pytest.mark.asyncio
async def test_apply_quality_failure_writes_nothing_and_rollback_on_persist_error(isolated_env, monkeypatch):
    from modules.management import sensitive_setup as ss_mod

    # 样本质量失败 → settings 和 pet.db 都不应被修改
    bad_samples = [_make_wav(190.0), _make_silent_wav(), _make_wav(190.0)]
    code, body = await ss_mod.apply_sensitive_setup(
        {"models": {"large": {"api_key": {"set": "sk-should-not-save"}}}},
        owner_samples=bad_samples,
    )
    assert code == 422 and body["code"] == "SAMPLE_QUALITY_FAILED"
    assert isolated_env["settings"].LARGE_MODEL_API_KEY == ""
    assert isolated_env["clf"].has_owner() is False

    # 写 pet.db 失败时，settings 回滚
    monkeypatch.setattr(isolated_env["store"], "update_config", MagicMock(side_effect=RuntimeError("db locked")))
    code_rb, body_rb = await ss_mod.apply_sensitive_setup({
        "models": {"large": {"api_key": {"set": "sk-will-rollback"}}},
        "pet": {"api_key": {"set": "sk-pet-fail"}},
    })
    assert code_rb == 500 and body_rb["code"] == "PERSIST_FAILED"
    assert isolated_env["settings"].LARGE_MODEL_API_KEY == ""


def test_api_auth_loopback_and_legacy_config_409(isolated_env, monkeypatch):
    import api.main as api_main

    monkeypatch.setattr(api_main, "_SIMPLE_API_KEY", "top-secret-key")
    client = TestClient(api_main.app)

    # 1) 无 X-API-Key 访问 /setup/sensitive/status → 401
    r_unauth = client.get("/setup/sensitive/status")
    assert r_unauth.status_code == 401

    # 2) 带正确 X-API-Key 访问 → 200
    r_ok = client.get("/setup/sensitive/status", headers={"X-API-Key": "top-secret-key"})
    assert r_ok.status_code == 200
    assert r_ok.json()["success"] is True

    # 3) 伪造公网 X-Forwarded-For → 403 LOOPBACK_ONLY
    r_remote = client.get(
        "/setup/sensitive/status",
        headers={"X-API-Key": "top-secret-key", "X-Forwarded-For": "8.8.8.8"},
    )
    assert r_remote.status_code == 403
    assert r_remote.json()["code"] == "LOOPBACK_ONLY"

    # 4) 旧 PUT /config/LARGE_MODEL_API_KEY → 409 USE_SENSITIVE_SETUP
    r_legacy = client.put(
        "/config/LARGE_MODEL_API_KEY",
        json={"value": "sk-old-path"},
        headers={"X-API-Key": "top-secret-key"},
    )
    assert r_legacy.status_code == 409
    assert r_legacy.json()["code"] == "USE_SENSITIVE_SETUP"


def test_system_permissions_mapping_and_pyobjc_fallback(monkeypatch):
    from modules.management import system_permissions as sp

    monkeypatch.setattr(sp.sys, "platform", "darwin")
    # PyObjC 缺失时诚实返回 unknown（绝不假装 granted）
    monkeypatch.setitem(sys.modules, "AVFoundation", None)
    monkeypatch.setitem(sys.modules, "Quartz", None)
    monkeypatch.setitem(sys.modules, "ApplicationServices", None)

    st = sp.get_all_permissions_status()
    assert st["microphone"]["state"] == "unknown"
    assert st["screen_recording"]["state"] == "unknown"
    assert st["screen_recording"]["restart_required"] is True
    assert st["accessibility"]["state"] == "unknown"
    assert st["accessibility"]["restart_required"] is True
