from lab_agent_gate.safety.killswitch import KillSwitch


def test_engage_clear(tmp_path):
    ks = KillSwitch(tmp_path / "KILL")
    assert not ks.is_engaged()
    ks.engage("alice")
    assert ks.is_engaged()
    assert ks.since() is not None
    ks.clear("alice")
    assert not ks.is_engaged()
    assert ks.status() == {"engaged": False, "since": None}


def test_external_touch_is_honoured(tmp_path):
    path = tmp_path / "KILL"
    path.touch()
    ks = KillSwitch(path)
    assert ks.is_engaged()
    assert ks.since() is None  # origin unknown, still engaged
