"""Bounded Message/ConversationMemory races on the ADMIN01 threaded path."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from types import SimpleNamespace

from app.rag.memory import ConversationMemory, Session


def test_concurrent_exchanges_keep_pairs_adjacent_in_memory_and_mongo_snapshots(monkeypatch):
    memory = ConversationMemory()
    snapshots = []
    gate = Barrier(2)
    monkeypatch.setattr(memory._mongo, "save_session",
                        lambda session: snapshots.append([(msg.role, msg.content) for msg in session.messages]))
    original = memory.add_message
    halves = Barrier(2)

    def pause_old_user_message(*args, **kwargs):
        result = original(*args, **kwargs)
        if result.role == "user":
            halves.wait(timeout=3)
        return result

    monkeypatch.setattr(memory, "add_message", pause_old_user_message)

    def send(number):
        gate.wait(timeout=3)
        memory.add_exchange("same", f"user-{number}", f"assistant-{number}")

    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(send, number) for number in (1, 2)]
            for future in futures:
                future.result(timeout=5)
        assert [len(snapshot) for snapshot in snapshots] == [2, 4]
        messages = memory.get_session_messages("same")
        assert [item["role"] for item in messages] == ["user", "assistant"] * 2
        assert sorted(item["content"] for item in messages if item["role"] == "user") == ["user-1", "user-2"]
        for question, answer in zip(messages[::2], messages[1::2]):
            assert question["content"].split("-")[1] == answer["content"].split("-")[1]
        assert not memory.get_session_messages("other")
    finally:
        memory.shutdown()


def test_in_flight_mongo_read_cannot_replace_live_session():
    memory = ConversationMemory()
    entered = Event()
    finished_write = Event()

    def load(session_id):
        if not entered.is_set():
            entered.set()
            assert finished_write.wait(timeout=4)
        return Session(session_id)

    memory._mongo = SimpleNamespace(enabled=True, load_session=load, save_session=lambda session: None)
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            reader = pool.submit(memory.get_history_for_query, "same")
            assert entered.wait(timeout=3)
            try:
                memory.add_exchange("same", "new question", "new answer")
            finally:
                finished_write.set()
            assert [message["content"] for message in reader.result(timeout=5)] == ["new question", "new answer"]
        assert [message["content"] for message in memory.get_history_for_query("same")] == ["new question", "new answer"]
    finally:
        memory.shutdown()
