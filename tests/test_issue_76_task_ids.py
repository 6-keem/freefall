"""Issue #76: the brain's task ids are never masked as card numbers."""

import itertools

import freefall.server as server
from freefall.config import Config
from freefall.screen_redact import ScreenRedactor, luhn
from freefall.server import Hub
from freefall.tasks import TaskStore


def test_no_task_id_passes_the_card_check_and_the_prompt_keeps_every_id(monkeypatch):
    # A block where ids that pass the Luhn check come often (4242424242424242 is one).
    monkeypatch.setattr(server, "_PROCESS_TASK_BASE", 4242424242424200)
    monkeypatch.setattr(server, "_HUB_TASK_BLOCKS", itertools.count())
    store = TaskStore(next_id=Hub(Config()).task_ids)
    ids = [store.add(f"Task {i}").id for i in range(200)]
    assert len(set(ids)) == 200 and ids == sorted(ids) and not any(luhn(str(i)) for i in ids)
    summary = store.summary()
    assert ScreenRedactor().text(summary) == summary
    assert all(f"#{i} " in summary for i in ids)


def test_the_block_of_a_hub_is_not_left():
    a = Hub(Config()).task_ids
    ids = [a() for _ in range(1000)]
    assert ids[-1] - ids[0] < server._TASK_ID_BLOCK
