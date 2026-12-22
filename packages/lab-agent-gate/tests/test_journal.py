import pytest

from lab_agent_gate.journal import MAX_TAIL, Journal, JournalError


def test_append_and_tail(tmp_path):
    j = Journal(tmp_path / "journal")
    for i in range(5):
        assert j.append("c1", "agent", f"entry {i}")["seq"] == i + 1
    tail = j.tail("c1", 2)
    assert [e["text"] for e in tail] == ["entry 3", "entry 4"]
    assert j.tail("other") == []


def test_validation(tmp_path):
    j = Journal(tmp_path / "journal")
    with pytest.raises(JournalError):
        j.append("c", "robot", "x")
    with pytest.raises(JournalError):
        j.append("c", "agent", "   ")
    with pytest.raises(JournalError):
        j.append("c", "agent", "x" * 8001)


def test_tail_cap(tmp_path):
    j = Journal(tmp_path / "journal")
    for i in range(MAX_TAIL + 5):
        j.append("c", "human", str(i))
    assert len(j.tail("c", 10**6)) == MAX_TAIL
