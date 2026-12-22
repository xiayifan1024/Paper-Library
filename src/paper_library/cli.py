"""Command-line interface shared by humans and the organizer."""

import argparse
import json
from pathlib import Path
import sys

from .inventory import check, scan
from .library import PaperLibrary, base_hash, plan_diagnostics
from .storage import LibraryStorage, atomic_write, encode, home_dir
from .validation import SCHEMA

def parser():
    root = argparse.ArgumentParser(prog="papers", description="本地论文库")
    root.add_argument("--root", type=Path, help="仅本次使用的论文库目录")
    commands = root.add_subparsers(dest="command", required=True)
    config = commands.add_parser("config", help="设置本机论文库目录")
    config.add_argument("directory", type=Path)
    init = commands.add_parser("init", help="初始化目录；也可直接处理普通 PDF 文件夹")
    init.add_argument("directory", type=Path, nargs="?")
    scan_parser = commands.add_parser("scan", help="只读盘点，无需已有 library.json")
    scan_parser.add_argument("--recursive", action="store_true",
                             help="递归列出未登记 PDF，不读取正文")
    commands.add_parser("migrate", help="解析旧 README，生成候选计划和差异清单")
    plan = commands.add_parser("plan", help="根据 JSON 提议生成入库计划")
    plan.add_argument("proposals", type=Path, nargs="?")
    inplace = commands.add_parser("plan-import", help="为未登记 PDF 生成原地登记计划")
    inplace.add_argument("--choices", type=Path,
                         help="可选的 JSON 选择文件：覆盖分类、标签或有依据的题名")
    links = commands.add_parser("plan-links", help="为已入库论文生成网址补录计划")
    links.add_argument("proposals", type=Path)
    apply = commands.add_parser("apply", help="执行已复核的计划")
    apply.add_argument("plan", type=Path)
    apply.add_argument("--move", action="store_true", help="提交后清理已核验的入库源件")
    apply.add_argument("--replace-readme", action="store_true",
                       help="迁移时先归档旧 README，再启用简版规则")
    commands.add_parser("recover", help="继续本机未完成的操作")
    status = commands.add_parser("status", help="更新阅读状态")
    status.add_argument("id")
    status.add_argument("status", choices=SCHEMA["definitions"]["paper"][
        "properties"]["reading_status"]["enum"])
    statuses = commands.add_parser("plan-status", help="按 ID 批量预览阅读状态变更")
    statuses.add_argument("proposals", type=Path)
    note = commands.add_parser("link-note", help="关联已有 Markdown 笔记")
    note.add_argument("id")
    note.add_argument("path")
    note.add_argument("--kind", choices=SCHEMA["definitions"]["note"][
        "properties"]["kind"]["enum"])
    verify = commands.add_parser("check", help="检查路径及引用关系")
    verify.add_argument("--deep", nargs="+", metavar="ID", default=[],
                        help="读取指定论文的全部 PDF，all 表示全部，可能触发下载")
    commands.add_parser("build", help="重建离线页面")
    return root


def execute(args):
    config = home_dir() / "config.json"
    cmd = args.command
    if cmd == "config":
        storage = LibraryStorage(args.directory)
        config.parent.mkdir(parents=True, exist_ok=True)
        settings = {"library_root": str(storage.root)}
        atomic_write(config, encode(settings))
        return settings
    if cmd == "init" and args.directory is not None:
        if args.root is not None and args.root.resolve() != args.directory.resolve():
            raise ValueError("init 的目录参数与 --root 指向了不同位置")
        return PaperLibrary(LibraryStorage(args.directory)).initialize_at()
    root = args.root
    if not root:
        if not config.exists():
            raise ValueError("请用 papers config 选择库根，或指定 --root")
        root = json.loads(config.read_bytes())["library_root"]
    storage = LibraryStorage(root)
    library = PaperLibrary(storage)
    if cmd == "scan":
        return scan(storage, library.data, recursive=args.recursive)
    if cmd == "init":
        return library.initialize()
    if cmd == "migrate":
        path, report = library.migration_plan()
        return {"plan": str(path) if path else None, **report}
    if cmd == "apply":
        return library.apply(args.plan, move=args.move,
                             replace_readme=args.replace_readme)
    if cmd == "recover":
        return library.apply()
    if cmd == "plan-links":
        path, results = library.plan_links(json.loads(args.proposals.read_bytes()))
        return {"plan": str(path), "results": results}
    if cmd == "plan-import":
        choices = None
        if args.choices:
            choices = json.loads(args.choices.read_bytes())
        path, results = library.plan_import(choices)
        plan = json.loads(Path(path).read_bytes())
        return {"plan": str(path), "results": results, **plan_diagnostics(plan)}
    if cmd == "plan-status":
        path, results = library.plan_status(
            json.loads(args.proposals.read_bytes()))
        return {"plan": str(path), "results": results}
    if cmd == "plan":
        if args.proposals:
            proposals = json.loads(args.proposals.read_bytes())
        else:
            inbox = scan(storage, library.data)["inbox"]
            proposals = [{"source": f["path"]} for f in inbox]
        path, results = library.plan(proposals)
        return {"plan": str(path), "results": results}
    if cmd == "status":
        return library.update_status(args.id, args.status)
    if cmd == "link-note":
        return library.link_note(args.id, args.path, args.kind)
    if cmd == "check":
        if args.deep:
            print("注意：即将读取选定 PDF，可能触发同步客户端下载。", file=sys.stderr,
                  flush=True)
        result = check(storage, library.require_data(), args.deep)
        return {**result, "sha256": base_hash(library.raw), "work": str(storage.work),
                "pending": library.pending.exists()}
    return library.build()


def main():
    if hasattr(sys.stdout, "reconfigure") and not sys.stdout.isatty():
        sys.stdout.reconfigure(encoding="utf-8")
    args = parser().parse_args()
    try:
        result = execute(args)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 1 if result.get("issues") else 0
    except (OSError, ValueError, KeyError, RuntimeError, TypeError) as exc:
        print(f"papers: {exc}", file=sys.stderr)
        return 2
