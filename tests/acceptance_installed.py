"""End-to-end acceptance using the installed console entry point.

Run from the project root:

    python tests/acceptance_installed.py --browser

All libraries, virtual environment files and private state live in a fresh
temporary directory. NODE_PATH may point at an existing Playwright installation;
Playwright is not a runtime dependency of the project.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import tomllib


PROJECT = Path(__file__).resolve().parents[1]


def run(command, env=None, cwd=None, expect=0):
    result = subprocess.run(
        [str(item) for item in command], env=env, cwd=cwd,
        capture_output=True, encoding="utf-8", errors="replace", check=False)
    if result.returncode != expect:
        raise AssertionError(
            f"command failed ({result.returncode} != {expect}): {command}\n"
            f"{result.stdout}\n{result.stderr}")
    return result


def papers(executable, state, *args, expect=0):
    env = os.environ.copy()
    env["PAPERS_HOME"] = str(state)
    result = run([executable, *args], env=env, cwd=Path(executable).parent)
    return json.loads(result.stdout) if result.stdout.strip() else {}


def pdf(label):
    return b"%PDF-1.4\n" + label.encode("ascii") + b"\n%%EOF\n"


def place(root, relative, content):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, str):
        content = content.encode("utf-8")
    path.write_bytes(content)
    return path


def snapshot(root):
    result = {}
    for path in root.rglob("*.pdf"):
        result[path.relative_to(root).as_posix()] = (
            hashlib.sha256(path.read_bytes()).hexdigest(),
            path.stat().st_mtime_ns,
        )
    return result


def install(project, workspace):
    copy = workspace / "project"
    ignore = shutil.ignore_patterns(
        ".local", ".release", "build", "__pycache__", "*.egg-info", "*.pyc", ".git")
    shutil.copytree(project, copy, ignore=ignore)
    venv = workspace / "venv"
    run([sys.executable, "-m", "venv", "--system-site-packages", venv])
    scripts = venv / ("Scripts" if os.name == "nt" else "bin")
    python = scripts / ("python.exe" if os.name == "nt" else "python")
    run([python, "-m", "pip", "install", "--no-build-isolation", "--no-deps",
         "--ignore-installed", copy], expect=0)
    executable = scripts / ("papers.exe" if os.name == "nt" else "papers")
    if not executable.is_file():
        raise AssertionError(f"console entry point not installed: {executable}")
    version = run([python, "-c",
                   "import importlib.metadata as m; print(m.version('paper-library-local'))"],
                   cwd=workspace)
    return executable, version.stdout.strip()


def ordinary_flow(executable, workspace, state):
    root = workspace / "普通 论文"
    place(root, "A.pdf", pdf("A"))
    place(root, "资料/2025/B.pdf", pdf("B"))
    originals = snapshot(root)
    before = papers(executable, state, "--root", root, "scan", "--recursive")
    assert len(before["archive"]) == 2 and not before["issues"]
    created = papers(executable, state, "init", root)
    assert created["revision"] == 1
    data = json.loads((root / "library.json").read_text("utf-8"))
    assert len(data["papers"]) == 2
    assert {p["reading_status"] for p in data["papers"]} == {"unknown"}
    assert set(data["collections"].values()) == {"01_未分类"}
    assert snapshot(root) == originals
    reused = papers(executable, state, "init", root)
    assert reused["state"] == "existing" and "plan-import" in reused["hint"]
    assert json.loads((root / "library.json").read_text("utf-8")) == data

    by_path = {p["files"][0]["path"]: p for p in data["papers"]}
    ids = {path: paper["id"] for path, paper in by_path.items()}
    statuses = workspace / "statuses.json"
    statuses.write_text(json.dumps([
        {"paper_id": ids["A.pdf"], "expected_status": "unknown",
         "status": "read", "rule": "用户指定 A 已读"},
        {"paper_id": ids["资料/2025/B.pdf"], "expected_status": "unknown",
         "status": "skimmed", "rule": "用户指定 B 略读"},
    ], ensure_ascii=False), encoding="utf-8")
    status_plan = papers(executable, state, "--root", root, "plan-status", statuses)
    assert [item["action"] for item in status_plan["results"]] == ["add", "add"]
    assert papers(executable, state, "--root", root, "apply",
                  status_plan["plan"])["revision"] == 2
    links = workspace / "links.json"
    links.write_text(json.dumps([{
        "paper_id": ids["A.pdf"],
        "links": {"project": "https://example.org/official-code"},
        "evidence": "作者官方仓库与合成论文标题互证",
    }], ensure_ascii=False), encoding="utf-8")
    link_plan = papers(executable, state, "--root", root, "plan-links", links)
    assert link_plan["results"][0]["action"] == "add"
    assert papers(executable, state, "--root", root, "apply",
                  link_plan["plan"])["revision"] == 3

    before_c = json.loads((root / "library.json").read_text("utf-8"))
    place(root, "资料/2025/C.pdf", pdf("C"))
    with_c = snapshot(root)
    listing = papers(executable, state, "--root", root, "scan", "--recursive")
    assert sum(not item["registered"] for item in listing["archive"]) == 1
    assert not listing["missing"]
    first = papers(executable, state, "--root", root, "plan-import")
    assert [(item["source"], item["action"]) for item in first["results"]] == [
        ("资料/2025/C.pdf", "add")]
    assert papers(executable, state, "--root", root, "apply",
                  first["plan"])["revision"] == 4
    second = papers(executable, state, "--root", root, "plan-import")
    assert second["results"] == []
    assert papers(executable, state, "--root", root, "apply",
                  second["plan"])["state"] == "unchanged"
    final = json.loads((root / "library.json").read_text("utf-8"))
    assert final["revision"] == 4 and len(final["papers"]) == 3
    assert final["papers"][:2] == before_c["papers"]
    assert snapshot(root) == with_c
    page = (root / "index.html").read_text("utf-8")
    assert "https://example.org/official-code" in page and "资料/2025/C.pdf" in page
    check = papers(executable, state, "--root", root, "check")
    assert not check["issues"] and check["papers"] == 3
    return root, final


def agent_flow(executable, workspace, state):
    root = workspace / "Agent 流程"
    place(root, "A.pdf", pdf("A"))
    place(root, "资料/2025/B.pdf", pdf("B"))
    place(root, "资料/2025/C.pdf", pdf("C"))
    originals = snapshot(root)
    choices = workspace / "choices.json"
    choices.write_text(json.dumps({
        "collections": [{"key": "11", "folder": "11_示例主题"}],
        "papers": [{
            "source": "资料/2025/B.pdf", "collection": "11",
            "title": "Agent 有依据的题名", "tags": ["示例标签"],
            "evidence": "合成 PDF 首页与用户确认",
        }],
    }, ensure_ascii=False), encoding="utf-8")
    batch = papers(executable, state, "--root", root, "plan-import",
                   "--choices", choices)
    assert len(batch["results"]) == 3
    assert all(item["action"] == "add" for item in batch["results"])
    assert next(item for item in batch["results"]
                if item["source"] == "资料/2025/B.pdf")["title_provisional"] is False
    assert papers(executable, state, "--root", root, "apply",
                  batch["plan"])["revision"] == 1
    data = json.loads((root / "library.json").read_text("utf-8"))
    by_path = {p["files"][0]["path"]: p for p in data["papers"]}
    ids = {path: paper["id"] for path, paper in by_path.items()}
    statuses = workspace / "agent-statuses.json"
    statuses.write_text(json.dumps([
        {"paper_id": ids["A.pdf"], "expected_status": "unknown",
         "status": "read", "rule": "用户指定 A 已读"},
        {"paper_id": ids["资料/2025/B.pdf"], "expected_status": "unknown",
         "status": "skimmed", "rule": "用户指定 B 略读"},
    ], ensure_ascii=False), encoding="utf-8")
    status_plan = papers(executable, state, "--root", root, "plan-status", statuses)
    papers(executable, state, "--root", root, "apply", status_plan["plan"])
    links = workspace / "agent-links.json"
    links.write_text(json.dumps([{
        "paper_id": ids["A.pdf"],
        "links": {"project": "https://example.org/official-code"},
        "evidence": "作者官方仓库与合成论文标题互证",
    }], ensure_ascii=False), encoding="utf-8")
    link_plan = papers(executable, state, "--root", root, "plan-links", links)
    papers(executable, state, "--root", root, "apply", link_plan["plan"])
    final = json.loads((root / "library.json").read_text("utf-8"))
    assert snapshot(root) == originals
    assert next(p for p in final["papers"] if p["files"][0]["path"] == "资料/2025/B.pdf"
                )["tags"] == ["示例标签"]
    return final


def legacy_flow(executable, workspace, state):
    root = workspace / "旧清单"
    (root / "00_待读论文").mkdir(parents=True)
    place(root, "10_主题/Bench.pdf", pdf("legacy"))
    old_readme = "- [Bench](<10_主题/Bench.pdf>) — 合成旧条目\n"
    place(root, "README.md", old_readme)
    originals = snapshot(root)
    result = papers(executable, state, "--root", root, "migrate")
    assert result["plan"] and result["papers"] == 1 and not result["issues"]
    assert not (root / "library.json").exists()
    applied = papers(executable, state, "--root", root, "apply", result["plan"])
    assert applied["revision"] == 1
    data = json.loads((root / "library.json").read_text("utf-8"))
    assert data["papers"][0]["reading_status"] == "unknown"
    assert (root / "README.md").read_text("utf-8") == old_readme
    assert snapshot(root) == originals
    assert not papers(executable, state, "--root", root, "check")["issues"]
    return data


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--browser", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="paper-library-acceptance-") as temp:
        workspace = Path(temp)
        state = workspace / "state"
        executable, version = install(PROJECT, workspace)
        with (PROJECT / "pyproject.toml").open("rb") as manifest:
            expected = tomllib.load(manifest)["project"]["version"]
        assert version == expected, (version, expected)
        empty = workspace / "空目录"
        empty.mkdir()
        first = papers(executable, state, "init", empty)
        assert first["revision"] == 1
        assert (empty / "library.json").is_file() and (empty / "index.html").is_file()
        assert not (state / "config.json").exists()

        protected = workspace / "网页冲突"
        protected.mkdir()
        page = place(protected, "index.html", b"<html>my own page</html>")
        place(protected, "A.pdf", pdf("A"))
        env = os.environ.copy()
        env["PAPERS_HOME"] = str(state)
        denied = run([executable, "init", protected], env=env, expect=2)
        assert "index.html" in denied.stderr
        assert page.read_bytes() == b"<html>my own page</html>"
        assert not (protected / "library.json").exists()

        readme_root = workspace / "普通 README"
        place(readme_root, "A.pdf", pdf("A"))
        readme = place(readme_root, "README.md",
                       "- [Paper](A.pdf)\n中文说明\n".encode("gbk"))
        readme_bytes = readme.read_bytes()
        readme_result = papers(executable, state, "init", readme_root)
        assert readme_result["revision"] == 1
        notice, = readme_result["notices"]
        assert notice["code"] == "readme_unreadable"
        assert readme.read_bytes() == readme_bytes
        assert readme_root.joinpath("library.json").is_file()

        missing_catalog = workspace / "仅旧网页"
        place(missing_catalog, "B.pdf", pdf("B"))
        papers(executable, state, "init", missing_catalog)
        old_page = missing_catalog.joinpath("index.html").read_bytes()
        missing_catalog.joinpath("library.json").unlink()
        env["PAPERS_HOME"] = str(state)
        blocked = run([executable, "init", missing_catalog], env=env,
                      cwd=Path(executable).parent, expect=2)
        assert "library.json" in blocked.stderr
        assert missing_catalog.joinpath("index.html").read_bytes() == old_page
        assert not missing_catalog.joinpath("library.json").exists()

        manual_root, manual = ordinary_flow(executable, workspace, state)
        agent = agent_flow(executable, workspace, state)
        legacy = legacy_flow(executable, workspace, state)
        assert len(legacy["papers"]) == 1

        def comparable(data):
            return {p["files"][0]["path"]: {
                "reading_status": p["reading_status"], "links": p.get("links", {})
            } for p in data["papers"]}
        assert comparable(manual) == comparable(agent)
        assert len(manual["papers"]) == len(agent["papers"]) == 3
        assert not (state / "config.json").exists()

        browser = "not requested"
        if args.browser:
            before = ((manual_root / "library.json").read_bytes(),
                      (manual_root / "index.html").read_bytes())
            result = run(["node", PROJECT / "tests" / "status_editor.cjs", manual_root],
                         env=os.environ.copy())
            assert "passed" in result.stdout
            assert before == ((manual_root / "library.json").read_bytes(),
                              (manual_root / "index.html").read_bytes())
            browser = "passed on disposable copy"
        print(json.dumps({
            "installed_version": version,
            "empty_init": "ok", "protected_page": "ok", "manual_flow": "ok",
            "agent_flow": "ok", "legacy_flow": "ok", "ordinary_readme": "ok",
            "missing_catalog_page": "ok", "browser": browser,
        }, ensure_ascii=False))


if __name__ == "__main__":
    main()
