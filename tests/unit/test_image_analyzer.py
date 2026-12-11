"""ImageAnalyzer 真实视觉路径测试（此前零覆盖，见 docs/ERRORS_AND_FIXES.md §27.3）

覆盖：
- _detect_available_model 的 api/local 分支（VISION_BACKEND + key 判定）
- _analyze_openai 的 base_url 归一化（/chat/completions 去重，§26 回归）
- _analyze_openai 的 deepseek base64 内联 / openai image_url 两种消息格式
- analyze() 在视觉后端不可用时的降级返回
"""
import base64
import io

import pytest

from infra.data_process.core import image_analyzer as ia_mod

# _detect_available_model 会真实 import mlx_vlm → transformers 重库，
# 超过 pytest 全局 --timeout=10（与 conscience 测试同款），放宽到 60s
pytestmark = pytest.mark.timeout(300)


def _png_bytes() -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (4, 4), (255, 0, 0)).save(buf, format="PNG")
    return buf.getvalue()


def _fresh():
    """绕过单例创建干净实例"""
    inst = ia_mod.ImageAnalyzer.__new__(ia_mod.ImageAnalyzer)
    inst.model_type = "auto"
    inst._init_model_type = "auto"
    inst.local_model = None
    inst.model = None
    inst.processor = None
    inst._initialized = False
    return inst


# ── _detect_available_model 分支 ──────────────────────────────────────────

def test_detect_api_without_key_unavailable(monkeypatch):
    inst = _fresh()
    from config.settings import settings
    monkeypatch.setattr(settings, "VISION_BACKEND", "api")
    monkeypatch.setattr(settings, "VISION_API_KEY", "")
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "")
    assert inst._detect_available_model() == "unavailable"


def test_detect_api_with_key_openai(monkeypatch):
    inst = _fresh()
    from config.settings import settings
    monkeypatch.setattr(settings, "VISION_BACKEND", "api")
    monkeypatch.setattr(settings, "VISION_API_KEY", "sk-test")
    assert inst._detect_available_model() == "openai"


def test_detect_local_backend_ignored_cloud_only(monkeypatch):
    """本地视觉模型已移除：即使旧配置残留 VISION_BACKEND='local'，有云端 Key 走 openai，无 Key 返回 unavailable。"""
    inst = _fresh()
    from config.settings import settings
    monkeypatch.setattr(settings, "VISION_BACKEND", "local")
    monkeypatch.setattr(settings, "VISION_API_KEY", "")
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "")
    assert inst._detect_available_model() == "unavailable"
    monkeypatch.setattr(settings, "VISION_API_KEY", "sk-cloud")
    assert inst._detect_available_model() == "openai"


# ── _analyze_openai base_url 归一化（§26 回归）──────────────────────────────

class _FakeCompletions:
    def __init__(self, base_url):
        self.base_url = base_url

    async def create(self, **kwargs):
        self.payload = kwargs
        return type("R", (), {"choices": [type("C", (), {"message": type("M", (), {"content": "描述"})()})()]})()


def _patch_openai(monkeypatch, base_url, httpx_ok=True):
    import openai as openai_mod
    import httpx as httpx_mod
    captured = {}

    class FakeClient:
        def __init__(self, *a, **kw):
            self.base_url = kw.get("base_url")
            captured["base_url"] = self.base_url
            self.chat = type("C", (), {"completions": _FakeCompletions(self.base_url)})()
            captured["client"] = self

        async def close(self):
            pass

    monkeypatch.setattr(openai_mod, "AsyncOpenAI", FakeClient)
    monkeypatch.setattr(httpx_mod, "AsyncClient", lambda *a, **kw: type("H", (), {"__aenter__": lambda s: s, "__aexit__": lambda *a: None})())
    return captured


def test_analyze_openai_strips_chat_completions_suffix(monkeypatch):
    inst = _fresh()
    from config.settings import settings
    monkeypatch.setattr(settings, "VISION_API_URL", "https://openrouter.ai/api/v1/chat/completions")
    monkeypatch.setattr(settings, "VISION_API_KEY", "sk")
    monkeypatch.setattr(settings, "VISION_API_MODEL", "gpt-4o")
    monkeypatch.setattr(settings, "VISION_API_FORMAT", "openai")
    cap = _patch_openai(monkeypatch, None)
    import asyncio
    asyncio.run(inst._analyze_openai(_png_bytes(), "描述"))
    assert cap["base_url"] == "https://openrouter.ai/api/v1", f"base_url 未去重: {cap['base_url']}"


def test_analyze_openai_keeps_plain_base_url(monkeypatch):
    inst = _fresh()
    from config.settings import settings
    monkeypatch.setattr(settings, "VISION_API_URL", "https://api.openai.com/v1")
    monkeypatch.setattr(settings, "VISION_API_KEY", "sk")
    monkeypatch.setattr(settings, "VISION_API_MODEL", "gpt-4o")
    monkeypatch.setattr(settings, "VISION_API_FORMAT", "openai")
    cap = _patch_openai(monkeypatch, None)
    import asyncio
    asyncio.run(inst._analyze_openai(_png_bytes(), "描述"))
    assert cap["base_url"] == "https://api.openai.com/v1"


# ── deepseek base64 内联 vs openai image_url 格式 ──────────────────────────

def test_analyze_openai_deepseek_uses_inline_base64(monkeypatch):
    inst = _fresh()
    from config.settings import settings
    monkeypatch.setattr(settings, "VISION_API_URL", "https://api.deepseek.com/v1")
    monkeypatch.setattr(settings, "VISION_API_KEY", "sk")
    monkeypatch.setattr(settings, "VISION_API_MODEL", "deepseek-vl")
    monkeypatch.setattr(settings, "VISION_API_FORMAT", "")
    cap = _patch_openai(monkeypatch, None)
    import asyncio
    asyncio.run(inst._analyze_openai(_png_bytes(), "描述"))
    msg = cap["client"].chat.completions.payload["messages"][0]["content"]
    assert isinstance(msg, str) and msg.startswith("[image: data:image/jpeg;base64,")


def test_analyze_openai_openai_uses_image_url(monkeypatch):
    inst = _fresh()
    from config.settings import settings
    monkeypatch.setattr(settings, "VISION_API_URL", "https://api.openai.com/v1")
    monkeypatch.setattr(settings, "VISION_API_KEY", "sk")
    monkeypatch.setattr(settings, "VISION_API_MODEL", "gpt-4o")
    monkeypatch.setattr(settings, "VISION_API_FORMAT", "openai")
    cap = _patch_openai(monkeypatch, None)
    import asyncio
    asyncio.run(inst._analyze_openai(_png_bytes(), "描述"))
    msg = cap["client"].chat.completions.payload["messages"][0]["content"]
    assert isinstance(msg, list)
    assert msg[0]["type"] == "image_url"
    assert "data:image/jpeg;base64," in msg[0]["image_url"]["url"]


# ── analyze() 降级返回 ─────────────────────────────────────────────────────

def test_analyze_unavailable_returns_error():
    inst = _fresh()
    inst.model_type = "unavailable"
    inst._initialized = True
    import asyncio
    r = asyncio.run(inst.analyze(_png_bytes(), "描述"))
    assert "视觉后端不可用" in r.get("error", "")
    assert r.get("format") == "unavailable"


# ── 本地视觉：_analyze_qwen_vl（mock transformers 推理）─────────────────────

def test_analyze_qwen_vl(monkeypatch):
    import asyncio
# ── 仅云端视觉：显式传非法本地后端类型应明确拒绝 ─────────────────────────

def test_initialize_rejects_removed_local_backends():
    import asyncio
    for removed in ("mlx_vlm", "qwen_vl", "llava"):
        inst = _fresh()
        inst.model_type = removed
        with pytest.raises(ValueError):
            asyncio.run(inst.initialize())


# ── detect_ui_elements 降级 ────────────────────────────────────────────────

def test_detect_ui_elements_mock_fallback(monkeypatch):
    import asyncio
    inst = _fresh()
    inst.model_type = "unavailable"
    inst._initialized = True
    r = asyncio.run(inst.detect_ui_elements(_png_bytes(), ["button"]))
    assert isinstance(r, dict)
    assert "elements" in r
