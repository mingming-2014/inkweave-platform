"""InkWeave 合笔 · 云端服务端入口（python3 -m inkweave app）。

零第三方依赖：标准库 ThreadingHTTPServer。
- 页面：inkweave/web/index.html（单页应用，含云服务接入层 inkweave/cloud/client.js 与官方云 SDK）
- 公开配置：/public-config.js 输出云服务 publicConfig（仅 endpoint / publishableKey / oauthRelayBaseUrl）
- 云能力全部在浏览器侧通过官方 SDK 直连云服务：数据表、登录（手机号/邮箱验证码 + 微信/WorkBuddy 授权）、
  用户私有文件存储、免密钥大模型；本进程不持有任何密钥，也不代理用户数据。
- 兼容旧版：inkweave/legacy_webapp.py（v1.0 单机工作台，python3 -m inkweave legacy-app）。
"""
from __future__ import annotations

import json
import mimetypes
import os
from pathlib import Path
from urllib.parse import unquote, urlparse



class AppError(Exception):
    """HTTP 层业务错误：带状态码，统一输出 {"error": "..."}。"""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


DEFAULT_HOST = os.environ.get("INKWEAVE_HOST") or "0.0.0.0"
DEFAULT_PORT = int(os.environ.get("PORT") or 0) or 8765

ROOT = Path(__file__).resolve().parent
WEB_DIR = ROOT / "web"
CLOUD_DIR = ROOT / "cloud"
REPO_ROOT = ROOT.parent
PUBLIC_CONFIG_FILE = REPO_ROOT / "inkweave.public.json"


def _load_public_config() -> dict | None:
    if not PUBLIC_CONFIG_FILE.exists():
        return None
    try:
        pc = json.loads(PUBLIC_CONFIG_FILE.read_text(encoding="utf-8"))
    except Exception:
        return None
    if not (pc.get("endpoint") and pc.get("publishableKey")):
        return None
    return {"endpoint": pc["endpoint"], "publishableKey": pc["publishableKey"],
            "oauthRelayBaseUrl": pc.get("oauthRelayBaseUrl") or ""}


class CloudState:
    """云端版应用只需要公开配置；不持有数据库、不保存任何密钥。"""

    def __init__(self, public_config: dict | None):
        self.public_config = public_config
        self.cloud_config = public_config  # 兼容旧字段名


def make_handler(state: CloudState):
    from http.server import BaseHTTPRequestHandler

    class Handler(BaseHTTPRequestHandler):  # noqa: N801
        server_version = "InkWeave/2.0"
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):
            return

        def _send(self, status: int, body: bytes, ctype: str, extra: dict | None = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def _json(self, obj, status: int = 200) -> None:
            self._send(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

        def _index(self) -> None:
            p = WEB_DIR / "index.html"
            if not p.exists():
                raise AppError(500, "前端资源缺失：inkweave/web/index.html")
            html = p.read_text(encoding="utf-8")
            cfg = "window.publicConfig = " + (
                json.dumps(state.public_config, ensure_ascii=False) if state.public_config else "null") + ";\n"
            html = html.replace("</head>", "<script>" + cfg + "</script>\n</head>", 1)
            return self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")

        def do_GET(self):  # noqa: N802
            path = urlparse(self.path).path
            try:
                if path in ("/", "/index.html"):
                    return self._index()
                if path == "/public-config.js":
                    body = "window.publicConfig = " + (
                        json.dumps(state.public_config, ensure_ascii=False) if state.public_config else "null") + ";\n"
                    return self._send(200, body.encode("utf-8"), "application/javascript; charset=utf-8")
                if path == "/sw.js":
                    p = WEB_DIR / "sw.js"
                    if p.exists():
                        return self._send(200, p.read_bytes(), "application/javascript; charset=utf-8")
                if path == "/favicon.ico":
                    return self._send(204, b"", "image/x-icon")
                if path == "/api/health":
                    return self._json({"ok": True, "cloud": state.public_config is not None})
                if path.startswith("/assets/"):
                    return self._asset(path[len("/assets/"):])
                raise AppError(404, f"未知路径：{path}")
            except AppError as exc:
                return self._json({"error": exc.message}, exc.status)
            except Exception as exc:  # noqa: BLE001
                return self._json({"error": f"{type(exc).__name__}: {exc}"}, 500)

        def do_POST(self):  # noqa: N802
            self._json({"error": "云端版应用的业务接口全部在浏览器侧直连云服务；此服务仅提供静态页面。"}, 404)

        def do_PUT(self):  # noqa: N802
            self.do_POST()

        def do_DELETE(self):  # noqa: N802
            self.do_POST()

        def _asset(self, rel: str) -> None:
            rel = unquote(rel)
            for base in (CLOUD_DIR, WEB_DIR):
                target = (base / rel).resolve()
                try:
                    target.relative_to(base.resolve())
                except ValueError:
                    continue
                if target.is_file():
                    ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
                    if target.suffix in (".js", ".mjs"):
                        ctype = "application/javascript; charset=utf-8"
                    elif target.suffix == ".css":
                        ctype = "text/css; charset=utf-8"
                    return self._send(200, target.read_bytes(), ctype)
            raise AppError(404, "资源不存在")

    return Handler


from http.server import ThreadingHTTPServer


class CloudServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, state: CloudState):
        self.state = state
        super().__init__(addr, make_handler(state))


def make_server(out_root: str | Path = "output", host: str = DEFAULT_HOST, port: int = DEFAULT_PORT,
                config_path: str | Path | None = None) -> CloudServer:
    pc = _load_public_config()
    return CloudServer((host, int(port)), CloudState(pc))


def serve_app(out_root: str | Path = "output", host: str = DEFAULT_HOST, port: int | None = None,
              open_browser: bool = True) -> int:
    port = DEFAULT_PORT if port is None else int(port)
    httpd = make_server(out_root, host, port)
    shown_host = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    url = f"http://{shown_host}:{httpd.server_address[1]}/"
    print(f"InkWeave 合笔 已启动：{url}")
    print(f"  云服务：{'已连接（publicConfig 已注入）' if httpd.state.public_config else '未连接（缺少 inkweave.public.json，云端功能将不可用）'}")
    print("  按 Ctrl+C 停止服务")
    if open_browser and host in ("127.0.0.1", "localhost", "::1", "0.0.0.0"):
        try:
            import webbrowser

            webbrowser.open(url)
        except Exception:
            pass
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止。")
    finally:
        httpd.server_close()
    return 0
