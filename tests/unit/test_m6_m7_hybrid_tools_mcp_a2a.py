"""M6 & M7 回归测试：Hybrid Top-K tools_search、MCP Annotations 安全映射、A2A Agent Card 与统一 Compose。"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

import infra.tool_manager.tools  # noqa: F401
from infra.mcp.combined_provider import CombinedToolProvider
from infra.mcp.transport import MCPToolDef, _tool_annotations
from infra.mcp.types import derive_mcp_risk_and_category
from infra.tool_manager.tools.tools_search import tools_search


def test_hybrid_tools_search_synonym_namespace_and_top_k():
    # 中英同义词召回（纯子串搜索无法命中的口语意图）
    r_git = tools_search(keyword="查代码改动", top_k=5)
    assert r_git["success"] is True
    assert r_git["count"] <= 5
    names_git = [t["name"] for t in r_git["tools"]]
    assert any(n in names_git for n in ("git_diff", "git_status"))

    r_web = tools_search(keyword="抓网页内容", top_k=5)
    names_web = [t["name"] for t in r_web["tools"]]
    assert any(n in names_web for n in ("web_fetch", "web_search"))

    # 命名空间前缀过滤 + Top-K 裁剪
    r_ns = tools_search(namespace="git", top_k=3)
    assert r_ns["count"] >= 1
    assert r_ns["count"] <= 3
    assert all(t["name"].startswith("git") for t in r_ns["tools"])

    # top_k=0 返回全量匹配
    r_all = tools_search(keyword="", top_k=0)
    assert r_all["count"] == r_all["total_matched"]
    assert r_all["count"] >= 100


def test_mcp_annotations_fail_closed_security_mapping():
    # destructiveHint=True → HIGH / mutation
    assert derive_mcp_risk_and_category({"destructiveHint": True}) == ("HIGH", "mutation")
    # destructive 优先级高于 readOnly
    assert derive_mcp_risk_and_category({"readOnlyHint": True, "destructiveHint": True}) == ("HIGH", "mutation")
    # readOnlyHint=True → LOW / query
    assert derive_mcp_risk_and_category({"readOnlyHint": True}) == ("LOW", "query")
    # 未声明或空 annotations → MEDIUM / mcp（fail-closed 不盲信为 LOW）
    assert derive_mcp_risk_and_category({}) == ("MEDIUM", "mcp")
    assert derive_mcp_risk_and_category(None) == ("MEDIUM", "mcp")

    # _tool_annotations 兼容对象属性与 dict
    obj = SimpleNamespace(annotations=SimpleNamespace(readOnlyHint=False, destructiveHint=True, idempotentHint=False))
    extracted = _tool_annotations(obj)
    assert extracted["destructiveHint"] is True
    assert extracted["idempotentHint"] is False

    # CombinedToolProvider 联动映射 MCPToolDef.annotations → ToolSpec
    class _FakeServerManager:
        def get_all_tools(self):
            return {
                "mcp_delete_db": MCPToolDef(
                    name="mcp_delete_db",
                    description="drop table",
                    server_name="db",
                    annotations={"destructiveHint": True, "idempotentHint": False},
                ),
                "mcp_read_docs": MCPToolDef(
                    name="mcp_read_docs",
                    description="read docs",
                    server_name="docs",
                    annotations={"readOnlyHint": True},
                ),
                "mcp_unknown": MCPToolDef(
                    name="mcp_unknown",
                    description="unknown",
                    server_name="ext",
                ),
            }

    provider = CombinedToolProvider(_FakeServerManager())  # type: ignore[arg-type]
    specs = provider.list_tools(source="mcp")
    assert specs["mcp_delete_db"].risk_level == "HIGH"
    assert specs["mcp_delete_db"].category == "mutation"
    assert specs["mcp_read_docs"].risk_level == "LOW"
    assert specs["mcp_read_docs"].category == "query"
    assert specs["mcp_unknown"].risk_level == "MEDIUM"


def test_a2a_agent_card_endpoint_and_unified_compose():
    import api.main as api_main

    client = TestClient(api_main.app)
    resp = client.get("/.well-known/agent.json")
    assert resp.status_code == 200
    card = resp.json()
    assert card["name"] == "Cortex Agent"
    assert card["capabilities"]["streaming"] is True
    assert card["capabilities"]["stateTransitionHistory"] is True
    assert "sse" in card["endpoints"]
    assert "observability" in card["endpoints"]
    assert card["protocols"]["cross_service"].startswith("A2A")
    assert len(card["skills"]) >= 3

    # 验证两套 docker-compose 已统一（无废弃 version: "3.8" 与旧镜像名）
    root = Path(__file__).resolve().parents[2]
    root_compose = (root / "docker-compose.yml").read_text(encoding="utf-8")
    sub_compose = (root / "docker" / "docker-compose.yml").read_text(encoding="utf-8")
    assert "cortex-agent-backend" in root_compose
    assert "humanoid-agi-backend" not in sub_compose
    assert 'version: "3.8"' not in sub_compose
    assert "../docker-compose.yml" in sub_compose
