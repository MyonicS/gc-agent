import json

from lab_agent_gate.safety.audit import AuditLog, redact


def test_append_and_chain_verifies(tmp_path):
    log = AuditLog(tmp_path / "audit.jsonl")
    log.append("a", role="agent", args={"x": 1})
    log.append("b", role="operator", result={"ok": True}, campaign="c1")
    lines = log.tail()
    assert [l["seq"] for l in lines] == [1, 2]
    assert lines[1]["prev"] == lines[0]["hash"]
    assert log.verify() is None


def test_redaction_and_truncation(tmp_path):
    log = AuditLog(tmp_path / "audit.jsonl")
    line = log.append("a", role="agent", args={"api_key": "s3cret", "Password": "x",
                                                "note": "y" * 1000, "nested": {"token": 1}})
    assert line["args"]["api_key"] == "<redacted>"
    assert line["args"]["Password"] == "<redacted>"
    assert line["args"]["nested"]["token"] == "<redacted>"
    assert line["args"]["note"].endswith("...<truncated>") and len(line["args"]["note"]) < 600
    assert redact([{"secret": 1}]) == [{"secret": "<redacted>"}]


def test_tamper_detected(tmp_path):
    path = tmp_path / "audit.jsonl"
    log = AuditLog(path)
    for i in range(4):
        log.append(f"e{i}", role="agent")
    lines = path.read_text().splitlines()
    doctored = json.loads(lines[1])
    doctored["event"] = "changed"
    lines[1] = json.dumps(doctored, sort_keys=True)
    path.write_text("\n".join(lines) + "\n")
    assert log.verify() == 2


def test_removed_line_detected(tmp_path):
    path = tmp_path / "audit.jsonl"
    log = AuditLog(path)
    for i in range(3):
        log.append(f"e{i}", role="agent")
    lines = path.read_text().splitlines()
    del lines[1]
    path.write_text("\n".join(lines) + "\n")
    assert log.verify() == 3
