"""§139：记忆焦点"按主题配比"的真实召回测试（真实 EventStore/FAISS， embedding 用确定性正交向量替身）"""
import pytest

from modules.memory.event_retrieval import EventRetrieval
from modules.memory.event_store import EventStore, MemoryEvent

TOPICS = {
    "coding": [1.0, 0.0, 0.0],
    "architecture": [0.0, 1.0, 0.0],
    "experience": [0.0, 0.0, 1.0],
}


class OrthogonalEmbedder:
    def embed(self, text):
        return list(TOPICS.get(text.strip().lower(), [0.0, 0.0, 0.0]))


@pytest.fixture
def store(tmp_path):
    s = EventStore(
        db_path=str(tmp_path / "focus.db"),
        faiss_index_path=str(tmp_path / "focus.faiss"),
        id_map_path=str(tmp_path / "focus.json"),
    )
    # 正交替身向量的维度固定为 3，绕开真实 embedding 模型的加载
    s._embedding_dim = 3
    return s


def _seed(store):
    """每个主题 6 条，用正交向量保证主题之间互不串召回"""
    ids = {}
    for topic, vec in TOPICS.items():
        ids[topic] = []
        for i in range(6):
            ev = MemoryEvent(
                fact=f"{topic} event {i}",
                keywords=[topic],
                importance=0.7,
                owner_id="large::test",
            )
            eid = store.save_event(ev)
            store._add_embedding_inner(eid, vec)
            ids[topic].append(eid)
    return ids


def _topic_of(fact):
    return fact.split(" ", 1)[0]


@pytest.mark.asyncio
async def test_quota_allocation_delivers_every_topic(store):
    ids = _seed(store)
    retrieval = EventRetrieval(store=store, embedder=OrthogonalEmbedder())

    result = await retrieval.retrieve_mixed(
        {"coding": 0.7, "architecture": 0.2, "experience": 0.1},
        max_results=5,
        threshold=0.10,
        owner_id="large::test",
    )

    counts = {t: sum(1 for ev in result if _topic_of(ev.fact) == t) for t in TOPICS}
    # 70/20/10、3 主题 → 目标 9 槽 → 最大余数法 6/2/1；
    # 旧实现把权重乘进分数，0.1 档被阈值整体抹掉（计数为 0），过不了这个断言。
    assert counts == {"coding": 6, "architecture": 2, "experience": 1}, counts
    assert len(result) == 9
    assert {ev.id for ev in result}.issubset(set(sum(ids.values(), [])))


@pytest.mark.asyncio
async def test_equal_weights_split_evenly(store):
    _seed(store)
    retrieval = EventRetrieval(store=store, embedder=OrthogonalEmbedder())
    result = await retrieval.retrieve_mixed(
        {"coding": 1.0, "architecture": 1.0},
        max_results=4,
        threshold=0.10,
        owner_id="large::test",
    )
    counts = {t: sum(1 for ev in result if _topic_of(ev.fact) == t) for t in TOPICS}
    assert counts["coding"] == 3 and counts["architecture"] == 3, counts  # 目标槽位 max(4, 3×2)=6
    assert counts["experience"] == 0


@pytest.mark.asyncio
async def test_invalid_weights_are_skipped(store):
    _seed(store)
    retrieval = EventRetrieval(store=store, embedder=OrthogonalEmbedder())
    result = await retrieval.retrieve_mixed(
        {"coding": float("nan"), "architecture": -1, "experience": 1.0},
        threshold=0.10,
        owner_id="large::test",
    )
    assert result
    assert all(_topic_of(ev.fact) == "experience" for ev in result)
