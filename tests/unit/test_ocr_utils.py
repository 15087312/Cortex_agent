"""infra.model.interface 测试：重导出符号契约"""
from infra.model import interface as model_interface


def test_model_interface_re_exports():
    from infra.model.base_model import BaseModelClient, ChatMessage, ChatResponse
    assert model_interface.BaseModelClient is BaseModelClient
    assert model_interface.ChatMessage is ChatMessage
    assert model_interface.ChatResponse is ChatResponse
    assert set(model_interface.__all__) == {"BaseModelClient", "ChatMessage", "ChatResponse"}
