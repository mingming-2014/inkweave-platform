"""InkWeave 命令行入口：python3 -m inkweave app / demo / mcp / import / declass / vault。"""
from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

from . import __version__
from .adapters import DEFAULT_TOPIC, build_participants
from .director import Director, RunTerminated
from .importer import import_sources, parse_import_file
from .mcp_http import ALL_SCOPES, DEFAULT_HTTP_PORT, OAuthApp, serve_http
from .mcp_server import serve_stdio
from .render import export_outputs
from .store import HubStore
from .vault import export_project, sync_project


def cmd_demo(args) -> int:
    out_root = Path(args.out)
    store = HubStore(out_root / "inkweave.db")
    try:
        participants = build_participants(args.mode)
    except RuntimeError as exc:
        print(f"[配置错误] {exc}", file=sys.stderr)
        return 2
    import_rows: list[dict] = []
    for f in args.import_file or []:
        try:
            import_rows.extend(parse_import_file(f))
        except Exception as exc:
            print(f"[导入文件错误] {f}：{exc}", file=sys.stderr)
            store.close()
            return 2
    if import_rows and args.quiet:
        print(f"[导入] 读取 {len(import_rows)} 行待入库")
    director = Director(store, participants, out_root=out_root, interactive=args.interactive,
                        max_revise_rounds=args.max_rounds, threshold=args.threshold, verbose=not args.quiet,
                        label_channel=args.label_channel)
    try:
        manifest = director.run(topic=args.topic or DEFAULT_TOPIC, import_rows=import_rows or None)
    except RunTerminated as exc:
        print(f"[已终止] 人工门禁 {exc.gate} 选择终止：流程停在 {exc.stage}，未交付任何终稿。", file=sys.stderr)
        store.close()
        return 3
    except NotImplementedError as exc:
        print(f"[未实现] {exc}", file=sys.stderr)
        store.close()
        return 4
    paths = export_outputs(store, manifest, out_root)

    rounds = manifest.get("rounds") or []
    first = rounds[0]["overall"] if rounds else None
    last = rounds[-1]["overall"] if rounds else None
    tot = (manifest.get("cost") or {}).get("total") or {}
    stats = manifest.get("stats") or {}
    print("\n================ 交付摘要 ================")
    print(f"项目      : {manifest['project_id']}  |  {manifest['title']}")
    print(f"评审      : 初评 {first} → 终评 {last} 分；共 {len(rounds)} 轮评审、{stats.get('revision_rounds', 0)} 轮修订")
    print(f"终稿      : {manifest.get('final_words', 0)} 字；证据 {len(manifest.get('evidence') or [])} 条；消息 {stats.get('messages', 0)} 条；产物 {stats.get('artifacts', 0)} 个版本")
    print(f"估算用量  : {tot.get('calls', 0)} 次调用，约 {tot.get('tokens_total', 0):,} tokens（按字数粗估）")
    if manifest.get("unresolved"):
        print(f"未决章节  : {', '.join(manifest['unresolved'])}（建议人工复核后再发布）")
    print("产物文件  :")
    for key in ("final_md", "article_html", "report_html", "bus", "manifest"):
        print(f"  - {paths[key]}")
    print("==========================================")
    store.close()
    return 0


def cmd_mcp(args) -> int:
    store = HubStore(args.db)
    try:
        return serve_stdio(store, identity=args.identity, dev_override=args.dev_override)
    finally:
        store.close()


def cmd_mcp_http(args) -> int:
    store = HubStore(args.db)
    try:
        return serve_http(store, host=args.host, port=args.port, identity=args.identity,
                          issuer=args.issuer, access_ttl=args.ttl, rate_limit=args.rate_limit)
    finally:
        store.close()


def cmd_mcp_token(args) -> int:
    import json
    store = HubStore(args.db)
    try:
        app = OAuthApp(store, host=args.host, port=args.port, identity=args.identity,
                       issuer=args.issuer, access_ttl=args.ttl)
        scopes = [s.strip() for s in args.scopes.split(",") if s.strip()]
        res = app.issue_capability_token(participant=args.participant, scopes=scopes,
                                         ceiling=args.ceiling, project_id=args.project, ttl=args.ttl)
        print(json.dumps(res, ensure_ascii=False, indent=1))
        print(f"\n# 客户端配置（token 只放 Authorization 头，不放查询串）：\n"
              f"# {{\"type\":\"http\",\"url\":\"{res['resource']}\","
              f"\"headers\":{{\"Authorization\":\"Bearer <access_token>\"}}}}", file=sys.stderr)
        return 0
    except ValueError as exc:
        print(f"[拒绝] {exc}", file=sys.stderr)
        return 2
    finally:
        store.close()


def cmd_import(args) -> int:
    out_root = Path(args.out)
    store = HubStore(out_root / "inkweave.db")
    try:
        rows: list[dict] = []
        for f in args.file:
            rows.extend(parse_import_file(f))
    except Exception as exc:
        print(f"[导入文件错误] {exc}", file=sys.stderr)
        store.close()
        return 2
    proj = store.get_project(args.project_id)
    if not proj:
        print("[错误] 找不到项目：请先运行 demo，或用 --project-id 指定已有项目（在流程开始前导入请用："
              "python3 -m inkweave demo --import <文件>）", file=sys.stderr)
        store.close()
        return 2
    if args.dry_run:
        from .importer import normalize_import_row
        ok = bad = 0
        for i, row in enumerate(rows, start=1):
            card, errors, warns = normalize_import_row(row, i)
            if errors:
                bad += 1
                print(f"  ✘ 第 {i} 行《{(row or {}).get('title') or '无题'}》：{'；'.join(errors)}")
            else:
                ok += 1
                print(f"  ✔ 第 {i} 行《{card['title']}》 [{card['source_type']}/{card['rights']}/{card['privacy']}]")
                for w in warns:
                    print(f"      ! {w}")
        print(f"[dry-run] 可入库 {ok} 行，无效 {bad} 行（未写入）")
        store.close()
        return 0 if ok else 1
    res = import_sources(store, proj["id"], rows)
    print(f"项目 {proj['id']} ｜ 导入 {len(rows)} 行 → 新增 {len(res['added'])} 张"
          + (f"（{', '.join(res['added'])}）" if res["added"] else "")
          + f"，重复 {len(res['duplicates'])} 张，无效 {len(res['invalid'])} 行"
          + (f"，其中 red {res['red']} 张" if res["red"] else ""))
    for bad in res["invalid"]:
        print(f"  ✘ 第 {bad['row']} 行《{bad['title']}》：{'；'.join(bad['errors'])}")
    for w in res["warnings"]:
        print(f"  ! 第 {w['row']} 行《{w['title']}》：{w['warning']}")
    store.close()
    return 0 if not res["invalid"] else 1


def cmd_exchange(args) -> int:
    import json
    from .exchange import export_inkweave, import_into_inkweave
    out_root = Path(args.out)
    store = HubStore(out_root / "inkweave.db")
    proj = store.get_project(args.project_id)
    if not proj:
        print("[错误] 找不到项目：请传入 --project-id（或先运行 demo）", file=sys.stderr)
        store.close()
        return 2
    try:
        if args.action == "export":
            env = export_inkweave(store, proj["id"], identity=args.identity)
            path = Path(args.file) if args.file else out_root / f"exchange-{proj['id']}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(env, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"已导出交换包 → {path}（{len(env['records'])} 条记录，schema {env['schema']}）")
            for w in env["warnings"]:
                print(f"  ! {w}")
        else:
            env = json.loads(Path(args.file).read_text(encoding="utf-8"))
            res = import_into_inkweave(store, proj["id"], env, actor=args.author or "human:exchange",
                                       identity=args.identity, derive_evidence=not args.no_evidence)
            print(res["message"])
            for r in res["rejected"]:
                print(f"  ✘ 第 {r['row']} 条《{r.get('title') or '无题'}》：{r['reason']}")
            for w in res["exchange_warnings"]:
                print(f"  ! {w}")
            for bad in res["invalid"]:
                print(f"  ✘ 第 {bad['row']} 行《{bad['title']}》：{'；'.join(bad['errors'])}")
            store.close()
            return 0 if not res["invalid"] and not res["rejected"] else 1
    except (ValueError, OSError) as exc:
        print(f"[错误] {exc}", file=sys.stderr)
        store.close()
        return 2
    store.close()
    return 0


def cmd_declass(args) -> int:
    out_root = Path(args.out)
    store = HubStore(out_root / "inkweave.db")
    proj = store.get_project(args.project_id)
    if not proj:
        print("[错误] 找不到项目：请传入 --project-id（或先运行 demo）", file=sys.stderr)
        store.close()
        return 2
    pid = proj["id"]
    try:
        if args.action == "list":
            recs = store.list_declass(pid, status=args.status)
            print(f"项目 {pid} ｜ 降级提案 {len(recs)} 条" + (f"（status={args.status}）" if args.status else ""))
            for r in recs:
                hits = "、".join(f["kind"] for f in r.get("findings") or []) or "未命中"
                print(f"  {r['id']} [{r['status']}] 来源 {r['source_id']} ｜ brief={r['brief']}")
                print(f"      扫描命中：{hits}" + (f" ｜ 审批人 {r['approved_by']}：{r.get('rationale')}" if r.get("approved_by") else ""))
            store.close()
            return 0
        by = args.by or f"human:{getpass.getuser()}"
        if args.action == "approve":
            rec = store.approve_declass(pid, args.id, by, args.reason or "")
            print(f"已批准 {rec['id']}：审批人 {rec['approved_by']}；云端视图此后只返回白名单 brief：{rec['brief']}")
        else:
            rec = store.revoke_declass(pid, args.id, by, args.reason or "")
            print(f"已撤销 {rec['id']}：操作人 {rec.get('revoked_by')}；云端视图回到匿名占位（下游标脏在 MVP-B 接入）")
        store.close()
        return 0
    except (ValueError, KeyError) as exc:
        print(f"[拒绝] {exc}", file=sys.stderr)
        store.close()
        return 2


def cmd_vault(args) -> int:
    store = HubStore(Path(args.out) / "inkweave.db")
    proj = store.get_project(args.project_id)
    if not proj:
        print("[错误] 找不到项目：请传入 --project-id（或先运行 demo）", file=sys.stderr)
        store.close()
        return 2
    try:
        if args.action == "export":
            res = export_project(store, proj["id"], args.vault)
            print(f"已导出终稿 → {res['path']}（{res['ref']}，sha256 {res['sha256'][:12]}…）")
        else:
            res = sync_project(store, proj["id"], args.vault, author=args.author or "human:local")
            print(f"[{res['status']}] {res.get('note') or ''}")
            if res.get("edit_ref"):
                print(f"  待审编辑产物：{res['edit_ref']}；差异 {res['diff']}")
            if res.get("conflict_path"):
                print(f"  冲突副本：{res['conflict_path']}")
            if res["status"] in ("conflict", "upstream_ahead"):
                store.close()
                return 1
    except ValueError as exc:
        print(f"[错误] {exc}", file=sys.stderr)
        store.close()
        return 2
    store.close()
    return 0


def cmd_legacy_app(args) -> int:
    from .legacy_webapp import serve_app
    return serve_app(out_root=args.out, host=args.host, port=args.port, open_browser=not args.no_browser)


def cmd_app(args) -> int:
    from .webapp import DEFAULT_HOST, DEFAULT_PORT, serve_app
    # 浏览器自动打开只给本机监听用；监听 0.0.0.0 时仍可用 127.0.0.1 打开
    host = args.host or DEFAULT_HOST
    open_browser = (not args.no_browser) and host in ("127.0.0.1", "localhost", "::1", "0.0.0.0")
    return serve_app(out_root=args.out, host=host, port=args.port or DEFAULT_PORT, open_browser=open_browser)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="inkweave", description="InkWeave（合笔）多模型协同写作平台原型")
    parser.add_argument("--version", action="version", version=f"inkweave {__version__}")
    sub = parser.add_subparsers(dest="cmd")

    d = sub.add_parser("demo", help="跑一遍完整的多模型协同写作演示")
    d.add_argument("--mode", choices=["mock", "auto", "real"], default="mock",
                   help="mock=全部占位生成；auto=有配置的参与方走真实接口、其余回退 mock；real=全部真实接口")
    d.add_argument("--topic", default=None, help=f"写作主题（默认：{DEFAULT_TOPIC}）")
    d.add_argument("--interactive", action="store_true", help="在终端真实选择三个人工门禁（默认自动通过）")
    d.add_argument("--max-rounds", type=int, default=2, help="最多修订轮数（默认 2）")
    d.add_argument("--threshold", type=float, default=80.0, help="评审通过阈值（默认 80）")
    d.add_argument("--out", default="output", help="输出根目录（默认 ./output）")
    d.add_argument("--quiet", action="store_true", help="少打印过程日志")
    d.add_argument("--label-channel", default="default", choices=["default", "internal", "public_account"],
                   help="AI 标识文案渠道模板（均为待法务确认的占位模板）")
    d.add_argument("--import", dest="import_file", action="append", default=[], metavar="FILE_OR_DIR",
                   help="人工导入资料来源（.csv / .json / .md 或目录，可重复）：在 S1 采集后登记为采集卡并派证据卡")
    d.set_defaults(func=cmd_demo)

    m = sub.add_parser("mcp", help="以 MCP stdio 服务暴露共享黑板（供 WorkBuddy / dsh / AnythingLLM 接入）")
    m.add_argument("--db", default="output/inkweave.db", help="Hub 数据库路径（默认 ./output/inkweave.db）")
    m.add_argument("--identity", default="cloud", choices=["cloud", "local"],
                   help="服务端身份：cloud=云端参与方（隐私上限 green，默认）；local=本机可信身份（可见 red）")
    m.add_argument("--dev-override", action="store_true",
                   help="仅测试/演示：允许请求参数 privacy_ceiling 临时提升上限，并在响应标记 simulated=true；生产禁用")
    m.set_defaults(func=cmd_mcp)

    mh = sub.add_parser("mcp-http", help="以 Streamable HTTP（无状态）+ OAuth 2.1 暴露共享黑板（MVP-C）")
    mh.add_argument("--db", default="output/inkweave.db", help="Hub 数据库路径（默认 ./output/inkweave.db）")
    mh.add_argument("--host", default="127.0.0.1", help="监听地址（默认 127.0.0.1，仅本机；对外暴露须自行加 TLS 与真实 IdP）")
    mh.add_argument("--port", type=int, default=DEFAULT_HTTP_PORT, help=f"监听端口（默认 {DEFAULT_HTTP_PORT}）")
    mh.add_argument("--identity", default="cloud", choices=["cloud", "local"],
                    help="服务端身份：cloud=云端参与方（隐私上限 green，默认）；local=本机可信身份（可见 red）")
    mh.add_argument("--issuer", default=None, help="授权服务器 issuer（默认 http://<host>:<port>；反向代理时按外部 URL 传）")
    mh.add_argument("--ttl", type=int, default=900, help="访问令牌有效期秒数（默认 900）")
    mh.add_argument("--rate-limit", type=int, default=120, help="每令牌每分钟请求上限（默认 120；0=不限）")
    mh.set_defaults(func=cmd_mcp_http)

    mt = sub.add_parser("mcp-token", help="本机管理员直发能力令牌（静态 Bearer 头客户端用；不走 OAuth 同意页）")
    mt.add_argument("--db", default="output/inkweave.db", help="Hub 数据库路径（默认 ./output/inkweave.db）")
    mt.add_argument("--host", default="127.0.0.1", help="目标 mcp-http 监听地址（须与服务一致，决定 aud/iss）")
    mt.add_argument("--port", type=int, default=DEFAULT_HTTP_PORT, help=f"目标 mcp-http 端口（默认 {DEFAULT_HTTP_PORT}）")
    mt.add_argument("--identity", default="cloud", choices=["cloud", "local"],
                    help="服务端身份（须与 mcp-http 一致；令牌上限不会超过身份上限）")
    mt.add_argument("--issuer", default=None, help="授权服务器 issuer（须与 mcp-http 一致）")
    mt.add_argument("--participant", required=True, help="参与方标识（写入令牌 sub 与审计，如 agent:workbuddy）")
    mt.add_argument("--scopes", required=True,
                    help=f"逗号分隔 scope（可选：{','.join(ALL_SCOPES)}）")
    mt.add_argument("--ceiling", default=None, choices=["green", "amber", "red"],
                    help="令牌隐私上限（缺省=身份上限；申请高于身份上限会被压回）")
    mt.add_argument("--project", default=None, help="绑定项目 id（绑定后只能访问该项目）")
    mt.add_argument("--ttl", type=int, default=900, help="令牌有效期秒数（默认 900）")
    mt.set_defaults(func=cmd_mcp_token)

    im = sub.add_parser("import", help="向已有项目人工导入来源（CSV/JSON/Markdown frontmatter → 采集卡；幂等去重）")
    im.add_argument("--file", action="append", required=True, metavar="FILE_OR_DIR", help="导入文件或目录（可重复）")
    im.add_argument("--project-id", default=None, help="目标项目（缺省为最新项目）")
    im.add_argument("--out", default="output", help="输出根目录（默认 ./output，库在 <out>/inkweave.db）")
    im.add_argument("--dry-run", action="store_true", help="只校验并打印，不写入数据库")
    im.set_defaults(func=cmd_import)

    ex = sub.add_parser("exchange", help="统一交换包（novel-asset-exchange/v1）：与 hebi 等平台互通采集卡/证据卡")
    ex.add_argument("action", choices=["export", "import"])
    ex.add_argument("--file", default=None, help="交换包 JSON 路径（export 缺省 <out>/exchange-<project>.json；import 必填）")
    ex.add_argument("--project-id", default=None, help="目标项目（缺省为最新项目）")
    ex.add_argument("--out", default="output", help="输出根目录（默认 ./output）")
    ex.add_argument("--identity", default="local", choices=["cloud", "local"],
                    help="服务端身份（默认 local）；交换包红线：red 资产一律不出域，cloud 身份导出时直接过滤")
    ex.add_argument("--author", default=None, help="导入署名（默认 human:exchange）")
    ex.add_argument("--no-evidence", action="store_true", help="导入时只入采集卡，不派证据卡")
    ex.set_defaults(func=cmd_exchange)

    dc = sub.add_parser("declass", help="隐私降级（red → 云端）：列出提案 / 人工批准 / 撤销（只有人能做，模型与 Agent 会被拒绝）")
    dc.add_argument("action", choices=["list", "approve", "revoke"])
    dc.add_argument("--id", default=None, help="提案编号，如 DC-S13（approve/revoke 必填）")
    dc.add_argument("--by", default=None, help="操作人（人类身份，如 compliance_officer:li；缺省 human:<登录名>）")
    dc.add_argument("--reason", default=None, help="理由（approve/revoke 必填，写入审计）")
    dc.add_argument("--status", default=None, choices=["pending_human", "approved", "revoked"], help="list 过滤状态")
    dc.add_argument("--project-id", default=None, help="目标项目（缺省为最新项目）")
    dc.add_argument("--out", default="output", help="输出根目录（默认 ./output）")
    dc.set_defaults(func=cmd_declass)

    v = sub.add_parser("vault", help="单人 Markdown 工作区：导出终稿到本地目录 / 回流本地编辑（不覆盖终稿，冲突写副本）")
    v.add_argument("action", choices=["export", "sync"])
    v.add_argument("--project-id", default=None, help="目标项目（缺省为最新项目）")
    v.add_argument("--vault", default="vault", help="本地 Vault 目录（默认 ./vault）")
    v.add_argument("--author", default=None, help="回流编辑的署名（默认 human:local）")
    v.add_argument("--out", default="output", help="输出根目录（默认 ./output）")
    v.set_defaults(func=cmd_vault)

    ap = sub.add_parser("app", help="启动云端版 Web 应用（浏览器侧直连云服务：登录 / 项目 / 资料库 / 写作 / 评审 / 合规交付 / 对话）")
    ap.add_argument("--out", default="output", help="数据根目录（默认 ./output；数据库与产物都在这里）")
    ap.add_argument("--host", default=None, help="监听地址（默认 0.0.0.0，或环境变量 INKWEAVE_HOST；本机使用可传 127.0.0.1）")
    ap.add_argument("--port", type=int, default=None, help="监听端口（默认环境变量 PORT，否则 8765）")
    ap.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    ap.set_defaults(func=cmd_app)

    lg = sub.add_parser("legacy-app", help="启动 v1.0 单机工作台（本地 SQLite / mock 流水线，保留用）")
    lg.add_argument("--out", default="output", help="数据根目录（默认 ./output）")
    lg.add_argument("--host", default="127.0.0.1", help="监听地址（默认 127.0.0.1）")
    lg.add_argument("--port", type=int, default=8765, help="监听端口（默认 8765）")
    lg.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    lg.set_defaults(func=cmd_legacy_app)
    return parser


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 1
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
