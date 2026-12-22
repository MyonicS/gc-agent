"""`gc-agent fresh-start` (lab_agent_gate/fresh_start.py).
Safety code: the refusals come first, each with nothing changed.
No Docker: test_deploy's fake `docker`; the gateway's part and the
acceptance checks are faked where the whole command runs, and tested on
their own below."""

import json
import re
from pathlib import Path

import pytest

from lab_agent_gate import deploy, fresh_start, gc_agent
from lab_agent_gate.fresh_start import FreshStartError
from lab_agent_gate.safety.killswitch import KillSwitch

from test_deploy import checkout, docker, git, hold_a_running_plan, lab  # noqa: F401 -- fixtures

OLD = "2026-11-01-separate-the-c4-isomers"        # an earlier campaign


def answers(*replies):
    """An ``ask`` that gives ``replies`` in turn, and the questions it was asked."""
    asked, left = [], list(replies)

    def ask(question):
        asked.append(question)
        return left.pop(0)
    return ask, asked


def lived_in(here):
    """sim-gc after a campaign: its record, folder, journal, run log, hints,
    a draft, its Tiled's storage and keys."""
    data = here.data("sim-gc")
    for rel, text in {
        f"state/campaigns/{OLD}.json": json.dumps({"slug": OLD}),
        f"state/journal/{OLD}.jsonl": '{"text": "first entry"}\n',
        f"scratch/campaigns/{OLD}/report.md": "the front\n",
        f"exchange/runs/{OLD}/run.log": "ran\n",
        "scratch/hints/INDEX.md": "# Hints\n- method.md: when designing a method\n"
                                  "- window.md: the TCD window\n- scorer.md: scoring\n",
        "scratch/hints/method.md": "start from the template\n",
        "scratch/hints/window.md": f"from {OLD}: the window closes at 3.1 min\n",
        "scratch/hints/scorer.md": "score quantities, not physics\n",
        "scratch/hints/proposed/draft.md": "a draft\n",
        "tiled/server.env": "TILED_ADMIN_PASSWORD=x\n",
    }.items():
        (data / rel).parent.mkdir(parents=True, exist_ok=True)
        (data / rel).write_text(text)
    for key in ("writer", "ro"):
        folder = here.secrets_dir / "tiled" / "sim-gc" / key
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "key").write_text("TILED_API_KEY=old\n")


@pytest.fixture
def started(lab, docker, monkeypatch):
    """sim-gc started and lived in; the gateway's part faked."""
    deploy.up("sim-gc", dev=False)
    lived_in(lab)
    gateway = {"methods": {"folder": "_archive_x", "archived": ["AGENT_c_001.M"], "kept": []},
               "lines": [[True, "GC methods: 1 archived"], [True, "the method list shows only the templates (5)"],
                         [True, "Tiled has no nodes but the key job's empty _key_check"]]}
    monkeypatch.setattr(fresh_start, "in_gateway", lambda *a: gateway)
    return lab


def unchanged(here):
    """What a refused fresh start must leave as it was."""
    return (sorted(str(p.relative_to(here.root)) for p in here.root.rglob("*") if ".git" not in p.parts),
            (here.data("sim-gc") / "state" / "deployed.json").read_text()
            if (here.data("sim-gc") / "state" / "deployed.json").exists() else None)


def refused(here, docker, match, name="pub-1"):
    _, calls = docker
    before, n = unchanged(here), len(calls())
    ask, asked = answers("sim-gc")
    with pytest.raises(FreshStartError, match=match):
        fresh_start.fresh_start("sim-gc", name, ask=ask, say=lambda s: None)
    assert asked == [] and len(calls()) == n and unchanged(here) == before


# ---- refused, with nothing changed (safety code) ---------------------------------------------

def test_an_external_tiled_is_refused(lab, docker):
    path = lab.setup_dir("sim-gc") / "setup.yaml"
    path.write_text(re.sub(r"(?m)^tiled: own.*$", "tiled:\n  external: {url: 'http://tiled.example:8000', "
                                                 "node: gc-agent/sim-gc}", path.read_text()))
    git(lab.settings_repo, "commit", "-qam", "the lab's Tiled")
    refused(lab, docker, "external Tiled")


def test_a_setup_without_templates_is_refused(started, docker):
    path = started.setup_dir("sim-gc") / "setup.yaml"
    path.write_text(re.sub(r"(?ms)^  templates: \[.*?\]\n", "", path.read_text()))
    git(started.settings_repo, "commit", "-qam", "no templates")
    refused(started, docker, "no gc.templates")


def test_an_engaged_kill_switch_is_refused(started, docker):
    KillSwitch(started.data("sim-gc") / "state" / "KILL").engage("anna")
    refused(started, docker, "kill switch is engaged.*would release it")


def test_a_kill_switch_engaged_while_you_choose_stops_before_anything_moves(started, docker):
    def ask(question):
        KillSwitch(started.data("sim-gc") / "state" / "KILL").engage("someone")
        return "sim-gc"
    with pytest.raises(FreshStartError, match="engaged meanwhile.*nothing was moved"):
        fresh_start.fresh_start("sim-gc", "pub-1", keep=_keep(started, []), ask=ask, say=lambda s: None)
    assert (started.data("sim-gc") / "state" / "KILL").exists()
    assert not (started.archive_dir / "sim-gc").exists()
    assert (started.secrets_dir / "tiled" / "sim-gc" / "writer" / "key").exists()


def test_a_dev_build_is_refused(started, docker):
    deploy.up("sim-gc", dev=True)
    refused(started, docker, "runs a dev build")


def test_uncommitted_settings_are_refused(started, docker):
    path = started.setup_dir("sim-gc") / "limits.json"
    path.write_text(path.read_text() + "\n")
    refused(started, docker, "settings not committed")


def test_a_running_plan_is_refused(started, docker):
    lock = hold_a_running_plan(started, "sim-gc")
    try:
        refused(started, docker, "a plan is running")
    finally:
        lock.release()


@pytest.mark.parametrize("name", ["", "../up", "a b", ".hidden"])
def test_a_name_that_is_not_one_folder_name_is_refused(started, docker, name):
    refused(started, docker, "can't name a folder", name=name)


def test_an_archived_folder_of_that_name_is_refused(started, docker):
    fresh_start.archived_folder(started, "sim-gc", "pub-1").mkdir(parents=True)
    refused(started, docker, "exists already")


def test_without_typing_the_setups_name_nothing_changes(started, docker):
    _, calls = docker
    before, n = unchanged(started), len(calls())
    with pytest.raises(FreshStartError, match="not confirmed"):
        fresh_start.fresh_start("sim-gc", "pub-1", keep=_keep(started, []),
                                ask=answers("yes")[0], say=lambda s: None)
    assert len(calls()) == n and unchanged(started) == before


def test_a_keep_file_naming_a_hint_not_there_is_refused(started, docker):
    _, calls = docker
    n = len(calls())
    with pytest.raises(FreshStartError, match=r"aren't there: \['nope.md'\]"):
        fresh_start.fresh_start("sim-gc", "pub-1", keep=_keep(started, ["method.md", "nope.md"]),
                                ask=answers("sim-gc")[0], say=lambda s: None)
    assert len(calls()) == n and not (started.archive_dir / "sim-gc").exists()


def _keep(here, names) -> Path:
    path = here.root.parent / "keep.txt"
    path.write_text("# kept\n" + "".join(f"{n}\n" for n in names))
    return path


# ---- the fresh start ------------------------------------------------------------------------

def test_the_data_folder_and_the_tiled_keys_move_and_the_setup_restarts(started, docker):
    _, calls = docker
    n = len(calls())
    about = fresh_start.fresh_start("sim-gc", "pub-1", keep=_keep(started, ["method.md"]),
                                    ask=answers("sim-gc")[0], say=lambda s: None)
    target = fresh_start.archived_folder(started, "sim-gc", "pub-1")
    # the old period, whole, in the archive; the keys beside its Tiled's server.env
    assert (target / "scratch" / "campaigns" / OLD / "report.md").is_file()
    assert (target / "tiled" / "server.env").is_file()
    assert (target / "tiled" / "keys" / "writer" / "key").read_text() == "TILED_API_KEY=old\n"
    assert (target / "tiled" / "keys" / "ro" / "key").is_file()
    assert oct((target / "tiled").stat().st_mode & 0o777) == "0o700"
    # no old key at the fixed place: the key job makes new ones
    assert not list((started.secrets_dir / "tiled" / "sim-gc").rglob("key"))
    # a new data folder, a new audit chain that begins with the fresh start
    new = started.data("sim-gc")
    assert not (new / "scratch" / "campaigns").exists()
    audit = [json.loads(x) for x in (new / "state" / "audit.jsonl").read_text().splitlines()]
    assert audit[0]["seq"] == 1 and audit[0]["event"] == "fresh_start"
    # stopped, then started
    verbs = [c[-1] if c[-1] == "down" else c[-3:] for c in calls()[n:] if c[0] == "compose"
             and "gc-agent-sim-gc" in c]
    assert verbs == ["down", ["up", "-d", "--remove-orphans"]]
    assert json.loads((new / "state" / "ABOUT.json").read_text()) == about
    assert about["name"] == "pub-1" and about["started_from"] == str(target)
    assert about["code"] and about["settings"]
    # every line green but the acceptance checks', which wait for pi: red until then
    assert about["check"]["ok"] is False and fresh_start.only_acceptance_pending(about["check"])
    assert about["templates"] == ["Automation_0003"]


def test_kept_hints_come_with_their_index_lines_and_drafts_never(started, docker):
    fresh_start.fresh_start("sim-gc", "pub-1", keep=_keep(started, ["method.md", "scorer.md"]),
                            ask=answers("sim-gc")[0], say=lambda s: None)
    hints = started.data("sim-gc") / "scratch" / "hints"
    assert sorted(p.name for p in hints.iterdir()) == ["INDEX.md", "method.md", "scorer.md"]
    assert (hints / "INDEX.md").read_text() == ("# Hints\n- method.md: when designing a method\n"
                                                "- scorer.md: scoring\n")


def test_at_the_terminal_each_hint_is_asked_and_one_naming_a_campaign_is_marked(started, docker):
    said = []
    ask, asked = answers("k", "maybe", "d", "k", "sim-gc")
    about = fresh_start.fresh_start("sim-gc", "pub-1", ask=ask, say=said.append)
    assert about["hints_kept"] == ["method.md", "window.md"]           # method k, scorer d, window k
    text = "\n".join(said)
    assert f"window.md\n  index: - window.md: the TCD window\n  NAMES AN EARLIER CAMPAIGN: {OLD}" in text
    assert "method.md\n  index: - method.md: when designing a method\n" in text
    assert len(asked) == 5                                              # "maybe" asked again
    # kept knowingly: the check is red and names the line
    assert about["check"]["ok"] is False
    assert f"an earlier campaign's name: scratch/hints/window.md:1: names {OLD}" in about["check"]["failed"]


def test_a_failed_check_is_loud_not_blocking(started, docker, monkeypatch, capsys):
    monkeypatch.setattr(fresh_start, "in_gateway", lambda *a: {
        "methods": None, "lines": [[False, "the method list: besides the templates: ['X']"]]})
    monkeypatch.setattr("builtins.input", answers("sim-gc")[0])
    code = gc_agent.main(["fresh-start", "sim-gc", "pub-1", "--keep", str(_keep(started, []))])
    out = capsys.readouterr().out
    assert code == 1 and "RED  the method list: besides the templates" in out and "FAILED" in out
    assert deploy.status("sim-gc")["fresh_start"]["ok"] is False        # status shows it
    assert deploy.deployed(started, "sim-gc")                              # and the setup runs


def test_a_setup_never_started_starts_its_first_period(lab, docker, monkeypatch):
    monkeypatch.setattr(fresh_start, "in_gateway", lambda *a: {"methods": None, "lines": []})
    about = fresh_start.fresh_start("sim-gc", "pub-1", ask=answers("sim-gc")[0], say=lambda s: None)
    assert about["started_from"] is None and fresh_start.only_acceptance_pending(about["check"])


def test_up_failing_after_the_move_says_where_the_data_went(started, docker, monkeypatch):
    monkeypatch.setenv("FAKE_DOCKER_FAIL", "up")
    with pytest.raises(FreshStartError, match="moved already"):
        fresh_start.fresh_start("sim-gc", "pub-1", keep=_keep(started, []),
                                ask=answers("sim-gc")[0], say=lambda s: None)
    about = json.loads((started.about_file("sim-gc")).read_text())
    assert about["check"]["ok"] is False and "not run" in about["check"]["failed"][0]


def test_a_clean_fresh_start_says_the_acceptance_checks_come_next(started, docker, monkeypatch, capsys):
    monkeypatch.setattr("builtins.input", answers("sim-gc")[0])
    code = gc_agent.main(["fresh-start", "sim-gc", "pub-1", "--keep", str(_keep(started, []))])
    out = capsys.readouterr().out
    assert code == 0
    assert "RED  the agent's acceptance checks: not yet" in out
    assert "start its first campaign on the page, then `gc-agent acceptance sim-gc`" in out


# ---- gc-agent acceptance: the check's last line, once pi runs ---------------------------------

@pytest.fixture
def fresh(started, docker, monkeypatch):
    """A period just begun by a fresh start; pi running, acceptance.sh faked."""
    fresh_start.fresh_start("sim-gc", "pub-1", keep=_keep(started, []),
                            ask=answers("sim-gc")[0], say=lambda s: None)
    monkeypatch.setattr(fresh_start, "pi_state", lambda *a: "running")
    return started


def fake_acceptance(monkeypatch, code):
    import subprocess
    monkeypatch.setattr(fresh_start.subprocess, "run",
                        lambda cmd, **kw: subprocess.CompletedProcess(cmd, code))


def about_of(here):
    return json.loads((here.about_file("sim-gc")).read_text())


def test_passing_acceptance_turns_the_check_green(fresh, monkeypatch):
    fake_acceptance(monkeypatch, 0)
    out = fresh_start.acceptance("sim-gc")
    check = about_of(fresh)["check"]
    assert check["ok"] is True and check["failed"] == []
    assert [x for x in check["lines"] if x[1].startswith("the agent's acceptance checks")] == [
        [True, check["lines"][-1][1]]]
    assert out[1].endswith("the check is green")


def test_failing_acceptance_keeps_it_red(fresh, monkeypatch):
    fake_acceptance(monkeypatch, 1)
    fresh_start.acceptance("sim-gc")
    check = about_of(fresh)["check"]
    assert check["ok"] is False and len(check["failed"]) == 1
    assert check["failed"][0].startswith("the agent's acceptance checks fail (exit 1")


def test_acceptance_is_refused_while_pi_isnt_running(fresh, monkeypatch):
    monkeypatch.setattr(fresh_start, "pi_state", lambda *a: "no_campaign")
    monkeypatch.setattr(fresh_start.subprocess, "run", lambda *a, **k: pytest.fail("ran the checks"))
    before = about_of(fresh)
    with pytest.raises(FreshStartError, match="pi isn't running in sim-gc .no_campaign.*Start a campaign"):
        fresh_start.acceptance("sim-gc")
    assert about_of(fresh) == before


def test_acceptance_without_a_fresh_start_records_nothing(started, docker, monkeypatch):
    monkeypatch.setattr(fresh_start, "pi_state", lambda *a: "running")
    fake_acceptance(monkeypatch, 0)
    out = fresh_start.acceptance("sim-gc")
    assert "nothing recorded" in out[1] and not (started.about_file("sim-gc")).exists()


def test_the_acceptance_command_exits_by_the_result(fresh, monkeypatch, capsys):
    fake_acceptance(monkeypatch, 1)
    assert gc_agent.main(["acceptance", "sim-gc"]) == 1
    fake_acceptance(monkeypatch, 0)
    assert gc_agent.main(["acceptance", "sim-gc"]) == 0
    assert about_of(fresh)["check"]["ok"] is True


# ---- the parts --------------------------------------------------------------------------------

def test_earlier_names_come_from_the_data_folder_and_every_archive(lab):
    for folder, slug in [(lab.data("sim-gc"), "2026-11-02-now"),
                         (lab.archive_dir / "sim-gc" / "2026-10-01-p0", "2026-09-30-older")]:
        (folder / "state" / "campaigns").mkdir(parents=True)
        (folder / "state" / "campaigns" / f"{slug}.json").write_text("{}")
    (lab.data("sim-gc") / "scratch" / "sessions" / "2026-11-03-chats").mkdir(parents=True)
    (lab.data("sim-gc") / "scratch" / "campaigns" / "abc").mkdir(parents=True)   # too short to mean anything
    # runs under a campaign named only in a plan's config
    (lab.archive_dir / "sim-gc" / "2026-10-01-p0" / "exchange" / "runs" / "step5-check").mkdir(parents=True)
    assert fresh_start.earlier_names(lab, "sim-gc") == {"2026-11-02-now", "2026-09-30-older",
                                                          "2026-11-03-chats", "step5-check"}


def test_the_scan_names_the_file_and_line_and_paths(tmp_path):
    (tmp_path / "state" / "journal").mkdir(parents=True)
    (tmp_path / "state" / "journal" / f"{OLD}.jsonl").write_text("x\n")
    (tmp_path / "scratch").mkdir()
    (tmp_path / "scratch" / "notes.md").write_text(f"one\ntwo {OLD}\n")
    (tmp_path / "tiled").mkdir()
    (tmp_path / "tiled" / "catalog.db").write_text(OLD)       # not the agent's to read: Tiled is checked itself
    assert fresh_start.scan(tmp_path, {OLD}) == [
        f"scratch/notes.md:2: names {OLD}",
        f"state/journal/{OLD}.jsonl: its path names {OLD}"]


def test_sim_gcs_templates_are_the_methods_gc_sim_ships():
    from gc_sim.serve import TEMPLATES

    from fakes import TEST_SETUPS
    from lab_agent_gate.manifest import load_setup
    from lab_agent_gate.plans import registry

    s = load_setup(TEST_SETUPS / "sim-gc", registry())
    assert sorted(s.gc.templates) == sorted(p.stem for p in TEMPLATES.glob("*.M"))


# ---- in the gateway's container --------------------------------------------------------------

class Answer:
    def __init__(self, status, body=None):
        self.status_code, self._body, self.text = status, body, json.dumps(body)

    def json(self):
        return self._body


@pytest.fixture
def gateway_cfg(lab):
    return gc_agent.config_for("sim-gc")


def test_the_archive_route_is_called_with_the_templates(gateway_cfg, monkeypatch):
    import httpx
    sent = {}
    monkeypatch.setattr(httpx, "get", lambda *a, **k: Answer(200))
    monkeypatch.setattr(httpx, "post", lambda url, json, timeout: sent.update(url=url, body=json)
                        or Answer(200, {"folder": "_archive_x", "archived": ["A.M", "B.M"], "kept": []}))
    result, line = fresh_start.archive_methods(gateway_cfg, "2026-11-17-pub-1")
    assert sent["url"].endswith("/methods/archive")
    assert sent["body"]["keep"] == list(gateway_cfg.setup.gc.templates)
    assert sent["body"]["label"] == "2026-11-17-pub-1"
    assert line == [True, "GC methods: 2 archived into _archive_x, the templates kept"]


@pytest.mark.parametrize("status, ok, says", [(404, True, "by hand"), (405, True, "by hand"),
                                              (422, False, "refused"), (409, False, "refused")])
def test_a_server_without_the_route_is_a_step_by_hand_and_a_refusal_is_red(gateway_cfg, monkeypatch,
                                                                            status, ok, says):
    import httpx
    monkeypatch.setattr(httpx, "get", lambda *a, **k: Answer(200))
    monkeypatch.setattr(httpx, "post", lambda *a, **k: Answer(status, {"detail": "no"}))
    _, line = fresh_start.archive_methods(gateway_cfg, "x")
    assert line[0] is ok and says in line[1]


def test_a_gc_server_that_never_answers_is_red(gateway_cfg, monkeypatch):
    import httpx

    def down(*a, **k):
        raise httpx.ConnectError("refused")
    monkeypatch.setattr(httpx, "get", down)
    monkeypatch.setattr(httpx, "post", lambda *a, **k: pytest.fail("posted to a server that's down"))
    assert fresh_start.archive_methods(gateway_cfg, "x", wait_s=0) == (
        None, [False, "the GC server at http://gc-sim:8031 doesn't answer: its methods weren't archived"])


@pytest.mark.parametrize("listed, ok", [("templates", True), ("extra", False), ("fewer", False)])
def test_the_method_list_shows_only_the_templates(gateway_cfg, monkeypatch, listed, ok):
    from lab_agent_gate.instrument import methods
    names = list(gateway_cfg.setup.gc.templates)
    names = {"templates": names, "extra": names + ["AGENT_c_001"], "fewer": names[1:]}[listed]
    monkeypatch.setattr(methods, "list_methods", lambda cfg: sorted(names))
    assert fresh_start.method_list_line(gateway_cfg)[0] is ok


class FakeNode(dict):
    pass


@pytest.mark.parametrize("nodes, ok", [({}, True), ({"_key_check": FakeNode()}, True),
                                       ({"_key_check": FakeNode(a=1)}, False),
                                       ({"_key_check": FakeNode(), "run-1": FakeNode()}, False)])
def test_tiled_may_hold_only_the_key_jobs_empty_container(gateway_cfg, monkeypatch, nodes, ok):
    import tiled.client

    from lab_agent_gate import tiled_ro
    monkeypatch.setattr(tiled_ro, "read_tiled_key", lambda path: "k")
    monkeypatch.setattr(tiled.client, "from_uri", lambda uri, api_key: FakeNode(nodes))
    assert fresh_start.tiled_line(gateway_cfg)[0] is ok


def test_a_failed_image_build_says_the_data_was_moved(lab, docker, monkeypatch):
    from lab_agent_gate import images

    def broken(*a, **k):
        raise images.ImageError("building gc-agent:x failed")
    monkeypatch.setattr(deploy, "up", broken)
    with pytest.raises(fresh_start.FreshStartError, match="(?s)building.*was moved already"):
        fresh_start.fresh_start("sim-gc", "pub-1", ask=answers("sim-gc")[0], say=lambda s: None)
