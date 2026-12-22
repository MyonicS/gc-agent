"""deployment/Dockerfile: the third-party
layer is made from the lock and the pyproject.toml files alone, so a code
change reuses it; our packages are installed from wheels; and the final
images take nothing from the source tree but the files named here."""

import re
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]

# Every file the final images take from the source tree, besides the wheels
# (the venv) and the built page. A new one needs its line here and a reason
# in the Dockerfile.
ALLOWED = {
    "/src/packages/lab-agent-gate/pi-extensions/lab-agent-ask/",
    "/src/packages/lab-agent-gate/pi-extensions/lab-subagents/",
    "/src/packages/pi-bridge/chat/chat.ts",
    "/src/packages/pi-bridge/chat/draw.ts",
    "/src/packages/pi-bridge/chat/logic.ts",
    "/src/packages/pi-bridge/chat/package.json",
    "/src/deployment/prepare_pi.sh",
    "/src/deployment/tiled/make_keys.py",
    "/src/deployment/tiled/check_keys.py",
    "/src/packages/lab-agent-gate/scripts/sandbox_acceptance.py",
    "/src/packages/lab-agent-gate/e2e/run_e2e.sh",
    "/src/packages/lab-agent-gate/e2e/summarize.py",
}


def lines() -> list[str]:
    text = (REPO / "deployment" / "Dockerfile").read_text().replace("\\\n", " ")
    return [" ".join(line.split()) for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]


def stages() -> dict[str, list[str]]:
    """Each stage's lines, by its name."""
    out: dict[str, list[str]] = {}
    for line in lines():
        m = re.fullmatch(r"FROM \S+ AS (\S+)", line)
        if m:
            current = out.setdefault(m.group(1), [])
        else:
            current.append(line)
    return out


def copies_from(stage_lines: list[str], source_stage: str) -> list[tuple[list[str], str]]:
    """(sources, destination) of each COPY --from=<source_stage>."""
    out = []
    for line in stage_lines:
        words = line.split()
        if words[0] == "COPY" and words[1] == f"--from={source_stage}":
            out.append((words[2:-1], words[-1]))
    return out


def test_every_workspace_member_is_in_the_dependencies_layer():
    members = tomllib.loads((REPO / "pyproject.toml").read_text())["tool"]["uv"]["workspace"]["members"]
    copied = {m for line in lines() for m in re.findall(r"^COPY (packages/[^/ ]+)/pyproject\.toml /src/\1/$", line)}
    assert copied == set(members)


def test_the_dependencies_are_installed_before_the_code():
    build = stages()["build"]
    deps = next(i for i, line in enumerate(build) if "uv sync --all-packages --no-install-workspace --no-dev --frozen" in line)
    code = build.index("COPY . /src")
    assert deps < code == len(build) - 1
    # nothing of our code before the layer: only the lock and the pyproject files
    for line in build[:deps]:
        if line.startswith("COPY ") and "--from=" not in line:
            assert re.fullmatch(r"COPY (uv\.lock pyproject\.toml /src/|packages/[^/ ]+/pyproject\.toml /src/packages/[^/ ]+/)", line), line


def test_our_packages_are_installed_from_wheels_and_gc_sim_only_in_its_image():
    s = stages()
    agent_sync = " ".join(line for line in s["venv-gc-agent"] if "uv sync" in line)
    sim_sync = " ".join(line for line in s["venv-gc-sim"] if "uv sync" in line)
    for sync in (agent_sync, sim_sync):
        assert "--no-editable" in sync and "--frozen" in sync and "--no-dev" in sync
    assert "--no-install-package gc-sim" in agent_sync
    assert "--no-install-package" not in sim_sync
    assert copies_from(s["gc-agent"], "venv-gc-agent") == [(["/opt/gc-agent/venv"], "/opt/gc-agent/venv")]
    assert copies_from(s["gc-sim"], "venv-gc-sim") == [(["/opt/gc-agent/venv"], "/opt/gc-agent/venv")]


def test_the_final_images_take_only_the_named_files_from_the_source():
    s = stages()
    final = s["base"] + s["gc-agent"] + s["gc-sim"]
    for line in final:
        if line.startswith("COPY "):
            assert "--from=" in line, f"copied from the build context: {line}"
    taken = {src for sources, _ in copies_from(final, "build") for src in sources}
    assert taken == ALLOWED
    for src in ALLOWED:
        assert (REPO / src.removeprefix("/src/")).exists(), src


def test_each_file_keeps_its_path_in_the_repo_under_opt_gc_agent():
    """The chat imports lab-agent-ask's rules by a relative path; pi_bridge,
    prepare_pi.sh and compose name these paths."""
    for sources, dest in copies_from(stages()["base"], "build"):
        for src in sources:
            rel = src.removeprefix("/src/")
            if dest.endswith("/") and not src.endswith("/"):
                assert dest == "/opt/gc-agent/" + rel.rsplit("/", 1)[0] + "/", (src, dest)
            else:
                assert dest == "/opt/gc-agent/" + rel, (src, dest)


def test_the_paths_the_code_names_are_in_the_image():
    from pi_bridge import chat, pi

    image = set()
    for sources, dest in copies_from(stages()["base"], "build"):
        for src in sources:
            image.add(dest + src.rsplit("/", 1)[1] if dest.endswith("/") and not src.endswith("/") else dest)

    def in_image(path: str) -> bool:
        return any(path == p or (p.endswith("/") and path.startswith(p)) for p in image)

    rel = lambda p: "/opt/gc-agent/" + str(Path(p).relative_to(chat.FILES))   # noqa: E731
    for path in (chat.CHAT_SCRIPT, chat.CHAT_DIR / "draw.ts", chat.CHAT_DIR / "logic.ts", chat.ASK_LOGIC):
        assert in_image(rel(path)), path
    assert in_image(str(pi.FILES / "deployment/prepare_pi.sh"))
    compose = (REPO / "deployment" / "compose.yaml").read_text() \
        + (REPO / "deployment" / "tiled" / "compose.yaml").read_text()
    assert "/opt/gc-agent/deployment/tiled/make_keys.py" in compose
    for path in re.findall(r"/opt/gc-agent/[\w./-]+\.(?:py|sh)", compose
                           + (REPO / "deployment" / "acceptance.sh").read_text()
                           + (REPO / "deployment" / "e2e.sh").read_text()):
        assert in_image(path), path


def test_the_agents_instructions_are_linked_from_lab_agent_gates_package_data():
    s = stages()
    for name in ("gc-agent", "gc-sim"):
        link = next(line for line in s[name] if "ln -s" in line)
        assert ("ln -s /opt/gc-agent/venv/lib/python3.13/site-packages/lab_agent_gate/agent-instructions "
                "/opt/gc-agent/agent-instructions") in link
        assert "test -f /opt/gc-agent/agent-instructions/AGENTS.md" in link
    assert (REPO / "packages/lab-agent-gate/src/lab_agent_gate/agent-instructions/AGENTS.md").is_file()
    python = re.search(r"FROM python:(\d+\.\d+)", "\n".join(lines())).group(1)
    assert python == "3.13"     # the link's site-packages path


def test_the_image_records_its_code():
    s = stages()
    for name in ("gc-agent", "gc-sim"):
        assert "ARG GC_AGENT_CODE=dev" in s[name]
        assert "ENV GC_AGENT_IMAGE_CODE=$GC_AGENT_CODE" in s[name]


def test_the_page_is_built_without_the_tests():
    frontend = stages()["frontend"]
    build = next(line for line in frontend if "vite build" in line)
    assert build == "RUN cd /build && rm -rf test && npx vite build"
    assert frontend.index(build) == len(frontend) - 1
