"""InkWeave Hub 的 Streamable HTTP 传输 + OAuth 2.1 认证（MVP-C，设计方案 §8.2/§8.5/§8.6）。

与 stdio（mcp_server.serve_stdio）并存：HTTP 侧**无状态**——每个请求的 params._meta 携带
protocolVersion / clientInfo，server/discover 不依赖 initialize 握手；GET/DELETE /mcp 返回 405
（SSE 长流与 subscriptions/listen 属 MVP-D）。

认证（纯标准库实现的原型授权服务器）：
- OAuth 2.1 授权码 + PKCE(S256)；公共客户端（token_endpoint_auth_method=none）；
- 动态客户端注册（POST /register）；client_id 为 https URL 时按 Client ID Metadata Documents
  拉取元数据校验 redirect_uris（CIMD 优先）；
- 资源指示器：aud = 规范资源 URI（<base>/mcp），换令牌与每次请求都校验；
- 授权响应带 iss（RFC 9207）；访问令牌为 HS256 JWT，短期有效（默认 900s）；
  refresh_token 轮换（旧 refresh 立即失效）；jti 吊销名单；
- token 只走 Authorization: Bearer 头，出现在查询串一律 401；
- 能力令牌携带 participant_id / project_id? / scopes[] / privacy_ceiling / exp；
  privacy_ceiling 由服务端按身份签发（cloud→green / local→red），请求参数不能提权；
  有效上限 = min(令牌上限, 服务端身份上限)；
- 工具按 scope 强制（映射见 TOOL_SCOPES）；按令牌限流（默认 120 次/分钟，429 + Retry-After）。

边界声明：这是**本机原型授权服务器**（同意页由运行服务的人点击批准），不是生产 IdP；
生产部署应换成真实身份提供商并加 TLS。签名密钥与客户端/refresh/吊销名单持久化在
<db 同目录>/mcp-http-state.json。

启动：python3 -m inkweave mcp-http --db output/inkweave.db
直发令牌（本机管理员）：python3 -m inkweave mcp-token --participant agent:x --scopes project.read,library.read
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import html
import json
import secrets
import threading
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .mcp_server import (
    IDENTITY_REGISTRY, LIST_TTL_MS, PRIVACY_RANK, PROMPTS, RESOURCE_SCOPES, RESOURCE_TEMPLATES,
    RESOURCE_TTL_MS, SERVER_INFO, SUPPORTED_PROTOCOL_VERSIONS, TOOLS, HubMCP, MCPServer,
    _parse_resource_uri, _prompt_messages, _read_resource, _resources_for_hub,
)
from .protocol import now_iso
from .store import HubStore

DEFAULT_HTTP_PORT = 8767  # 8766 在本机被系统策略拒绝绑定（WinError 10013），故用 8767
ACCESS_TTL_DEFAULT = 900          # 访问令牌默认 15 分钟
CODE_TTL = 60                     # 授权码一次性、60 秒有效
PENDING_TTL = 300                 # 同意页请求 5 分钟有效
RATE_LIMIT_DEFAULT = 120          # 每令牌每分钟请求数
MAX_BODY = 1 << 20                # 请求体上限 1 MiB

ALL_SCOPES = (
    "project.read", "library.read", "library.write", "artifact.publish", "review.submit",
    "message.post", "doc.suggest", "decision.request", "decision.record", "export", "admin",
)

# 工具 → 最小 scope（设计方案 §8.3 权限列；read_artifact 按表归 project.read）
TOOL_SCOPES = {
    "inkweave_list_projects": "project.read",
    "inkweave_get_brief": "project.read",
    "inkweave_list_artifacts": "project.read",
    "inkweave_read_artifact": "project.read",
    "inkweave_list_messages": "project.read",
    "inkweave_list_tasks": "project.read",
    "inkweave_get_run_status": "project.read",
    "inkweave_get_document_blocks": "project.read",
    "inkweave_search_sources": "library.read",
    "inkweave_get_source": "library.read",
    "inkweave_search_evidence": "library.read",
    "inkweave_list_inspirations": "library.read",
    "inkweave_get_library_catalog": "library.read",
    "inkweave_get_taxonomy": "library.read",
    "inkweave_lint_text": "library.read",
    "inkweave_add_source": "library.write",
    "inkweave_add_evidence": "library.write",
    "inkweave_add_inspiration": "library.write",
    "inkweave_classify_cards": "library.write",
    "inkweave_format_citation": "library.write",
    "inkweave_publish_artifact": "artifact.publish",
    "inkweave_submit_review": "review.submit",
    "inkweave_post_message": "message.post",
    "inkweave_propose_suggestion": "doc.suggest",
    "inkweave_request_decision": "decision.request",
    "inkweave_export_document": "export",
    "inkweave_export_exchange": "export",
    "inkweave_import_exchange": "library.write",
}


def _template_kind(uri_template: str) -> str:
    """资源模板 URI → 资源类型（与 _parse_resource_uri 的类型名一致）。"""
    if uri_template.endswith("/brief"):
        return "brief"
    if uri_template.endswith("/style-guide"):
        return "style-guide"
    if uri_template.endswith("/library/catalog"):
        return "catalog"
    if uri_template.endswith("/library/taxonomy"):
        return "taxonomy"
    if uri_template.endswith("/library/source-map"):
        return "source-map"
    if "/artifacts/" in uri_template:
        return "artifact"
    if "/docs/" in uri_template:
        return "doc-blocks"
    raise ValueError(f"未知资源模板：{uri_template}")


class AuthError(Exception):
    """OAuth 端点错误：携带 HTTP 状态码与 OAuth error code。"""

    def __init__(self, status: int, error: str, description: str = ""):
        super().__init__(description or error)
        self.status = status
        self.error = error
        self.description = description


# ---------------------------------------------------------------------- JWT（HS256，标准库）
def _b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64u_decode(seg: str) -> bytes:
    return base64.urlsafe_b64decode(seg + "=" * (-len(seg) % 4))


def jwt_sign(claims: dict, key: bytes) -> str:
    header = _b64u(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode("utf-8"))
    payload = _b64u(json.dumps(claims, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
    sig = hmac.new(key, f"{header}.{payload}".encode("ascii"), hashlib.sha256).digest()
    return f"{header}.{payload}.{_b64u(sig)}"


def jwt_verify(token: str, key: bytes) -> dict:
    """验签并返回 claims；格式/签名错误抛 ValueError（exp/iss/aud 由调用方校验）。"""
    parts = (token or "").split(".")
    if len(parts) != 3:
        raise ValueError("令牌格式错误")
    header = json.loads(_b64u_decode(parts[0]))
    if header.get("alg") != "HS256":
        raise ValueError("不支持的令牌算法")
    expect = hmac.new(key, f"{parts[0]}.{parts[1]}".encode("ascii"), hashlib.sha256).digest()
    if not hmac.compare_digest(expect, _b64u_decode(parts[2])):
        raise ValueError("令牌签名无效")
    return json.loads(_b64u_decode(parts[1]))


def _s256(verifier: str) -> str:
    return _b64u(hashlib.sha256(verifier.encode("ascii")).digest())


def _redirect(base: str, params: dict) -> str:
    sep = "&" if "?" in base else "?"
    return base + sep + urllib.parse.urlencode(params)


def _is_https_url(s: str) -> bool:
    p = urllib.parse.urlsplit(s)
    return p.scheme == "https" and bool(p.netloc) and not p.fragment


class OAuthApp:
    """授权服务器 + MCP 资源服务器（同一进程，原型形态）。"""

    def __init__(self, store: HubStore, host: str = "127.0.0.1", port: int = DEFAULT_HTTP_PORT,
                 identity: str = "cloud", issuer: str | None = None,
                 access_ttl: int = ACCESS_TTL_DEFAULT, rate_limit: int = RATE_LIMIT_DEFAULT):
        if identity not in IDENTITY_REGISTRY:
            raise ValueError(f"未知身份：{identity}")
        self.store = store
        self.identity = identity
        self.server_ceiling = IDENTITY_REGISTRY[identity]["ceiling"]
        self.issuer = (issuer or f"http://{host}:{port}").rstrip("/")
        self.resource = f"{self.issuer}/mcp"
        self.access_ttl = int(access_ttl)
        self.rate_limit = int(rate_limit)
        self.state_path = Path(store.db_path).resolve().parent / "mcp-http-state.json"
        self._lock = threading.Lock()
        self._codes: dict[str, dict] = {}      # 授权码（一次性，内存）
        self._pending: dict[str, dict] = {}    # 同意页请求（内存）
        self._hits: dict[str, list] = {}       # 限流窗口（按令牌 sub）
        state = self._load_state()
        self._key = bytes.fromhex(state["key"])
        self._clients: dict[str, dict] = state.get("clients", {})
        self._refresh: dict[str, dict] = state.get("refresh", {})
        self._revoked: set[str] = set(state.get("revoked_jti", []))
        self._mcp = MCPServer(store, identity=identity)
        if not self.state_path.exists():
            self._save_state()  # 首次生成密钥立即落盘：mcp-token 等独立进程须共用同一密钥

    # ------------------------------------------------------------ 状态持久化
    def _load_state(self) -> dict:
        if self.state_path.exists():
            try:
                return json.loads(self.state_path.read_text(encoding="utf-8"))
            except Exception:
                pass
        return {"key": secrets.token_hex(32)}

    def _save_state(self) -> None:
        data = {"key": self._key.hex(), "clients": self._clients, "refresh": self._refresh,
                "revoked_jti": sorted(self._revoked), "saved_at": now_iso()}
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_path.with_name(self.state_path.name + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.state_path)
        try:
            self.state_path.chmod(0o600)
        except OSError:
            pass

    # ------------------------------------------------------------ 令牌
    def _issue_jwt(self, *, participant: str, scopes: list[str], ceiling: str,
                   project_id: str | None, client_id: str, ttl: int) -> tuple[str, dict]:
        now = int(time.time())
        claims = {
            "iss": self.issuer, "sub": participant, "client_id": client_id, "aud": self.resource,
            "iat": now, "exp": now + int(ttl), "jti": secrets.token_urlsafe(12),
            "scopes": list(scopes), "privacy_ceiling": ceiling,
        }
        if project_id:
            claims["project_id"] = project_id
        return jwt_sign(claims, self._key), claims

    def _verify_bearer(self, token: str) -> dict:
        # 密钥以状态文件为准：mcp-token 独立进程可能先于本进程落盘密钥
        try:
            on_disk = json.loads(self.state_path.read_text(encoding="utf-8")).get("key")
            if on_disk and on_disk != self._key.hex():
                self._key = bytes.fromhex(on_disk)
        except (OSError, ValueError):
            pass
        claims = jwt_verify(token, self._key)
        now = time.time()
        if claims.get("iss") != self.issuer:
            raise ValueError("iss 与本机授权服务器不符")
        if claims.get("aud") != self.resource:
            raise ValueError("aud 与本机资源 URI 不符（资源指示器校验失败）")
        if float(claims.get("exp", 0)) <= now:
            raise ValueError("令牌已过期")
        if claims.get("jti") in self._revoked:
            raise ValueError("令牌已被吊销")
        if claims.get("privacy_ceiling") not in PRIVACY_RANK:
            raise ValueError("令牌缺少合法 privacy_ceiling")
        return claims

    def _effective_ceiling(self, claims: dict) -> str:
        """有效上限 = min(令牌上限, 服务端身份上限)：令牌不能越过服务端身份。"""
        tok = claims["privacy_ceiling"]
        return tok if PRIVACY_RANK[tok] <= PRIVACY_RANK[self.server_ceiling] else self.server_ceiling

    def _check_rate(self, sub: str) -> None:
        if self.rate_limit <= 0:
            return
        now = time.time()
        with self._lock:
            hits = [t for t in self._hits.get(sub, []) if now - t < 60]
            if len(hits) >= self.rate_limit:
                raise AuthError(429, "rate_limited", f"超过每令牌限流（{self.rate_limit} 次/分钟）")
            hits.append(now)
            self._hits[sub] = hits

    # ------------------------------------------------------------ OAuth 元数据
    def as_metadata(self) -> dict:
        return {
            "issuer": self.issuer,
            "authorization_endpoint": f"{self.issuer}/authorize",
            "token_endpoint": f"{self.issuer}/token",
            "registration_endpoint": f"{self.issuer}/register",
            "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["none"],
            "scopes_supported": list(ALL_SCOPES),
            "authorization_response_iss_parameter_supported": True,
            "client_id_metadata_document_supported": True,
        }

    def resource_metadata(self) -> dict:
        return {
            "resource": self.resource,
            "authorization_servers": [self.issuer],
            "scopes_supported": list(ALL_SCOPES),
            "bearer_methods_supported": ["header"],
            "resource_name": "InkWeave 共享黑板 MCP Hub",
        }

    # ------------------------------------------------------------ 动态客户端注册
    def register_client(self, meta: dict) -> dict:
        redirect_uris = meta.get("redirect_uris") or []
        if not isinstance(redirect_uris, list) or not redirect_uris:
            raise AuthError(400, "invalid_client_metadata", "必须提供 redirect_uris")
        for u in redirect_uris:
            p = urllib.parse.urlsplit(str(u))
            if p.fragment or p.scheme not in ("http", "https") or not p.netloc:
                if not (p.scheme == "http" and p.hostname in ("127.0.0.1", "localhost", "::1")):
                    raise AuthError(400, "invalid_client_metadata", f"非法 redirect_uri：{u}")
        grant_types = meta.get("grant_types") or ["authorization_code"]
        if "authorization_code" not in grant_types:
            raise AuthError(400, "invalid_client_metadata", "原型仅支持 authorization_code（可加 refresh_token）")
        if meta.get("token_endpoint_auth_method", "none") != "none":
            raise AuthError(400, "invalid_client_metadata", "原型仅支持公共客户端（token_endpoint_auth_method=none）")
        client_id = meta.get("client_id")
        if client_id:
            # CIMD：client_id 为 https URL 时拉取 Client ID Metadata Document 校验
            if not _is_https_url(str(client_id)):
                raise AuthError(400, "invalid_client_metadata", "自带 client_id 必须是 https URL（CIMD）")
            try:
                req = urllib.request.Request(str(client_id), headers={"Accept": "application/json"})
                with urllib.request.urlopen(req, timeout=5) as resp:
                    doc = json.loads(resp.read().decode("utf-8"))
            except Exception as exc:
                raise AuthError(400, "invalid_client_metadata", f"无法读取 Client ID Metadata Document：{exc}")
            doc_uris = doc.get("redirect_uris") or []
            if not set(map(str, redirect_uris)) <= set(map(str, doc_uris)):
                raise AuthError(400, "invalid_client_metadata", "redirect_uris 与 CIMD 文档声明不一致")
        else:
            client_id = f"client_{secrets.token_urlsafe(9)}"
        with self._lock:
            self._clients[client_id] = {
                "client_id": client_id, "client_name": meta.get("client_name") or client_id,
                "redirect_uris": [str(u) for u in redirect_uris], "grant_types": grant_types,
                "registered_at": now_iso(), "cimd": bool(meta.get("client_id")),
            }
            self._save_state()
        return {"client_id": client_id, "client_name": self._clients[client_id]["client_name"],
                "redirect_uris": self._clients[client_id]["redirect_uris"],
                "grant_types": grant_types, "token_endpoint_auth_method": "none"}

    # ------------------------------------------------------------ 授权端点（同意页）
    def authorize_page(self, q: dict) -> str:
        if q.get("response_type") != "code":
            raise AuthError(400, "unsupported_response_type", "仅支持 response_type=code")
        client = self._clients.get(q.get("client_id", ""))
        if not client:
            raise AuthError(400, "invalid_client", "未注册的 client_id（先 POST /register）")
        redirect_uri = q.get("redirect_uri", "")
        if redirect_uri not in client["redirect_uris"]:
            raise AuthError(400, "invalid_request", "redirect_uri 与注册值不一致")
        if not q.get("code_challenge") or q.get("code_challenge_method") != "S256":
            raise AuthError(400, "invalid_request", "OAuth 2.1 要求 PKCE S256")
        resource = q.get("resource", "")
        if resource != self.resource:
            raise AuthError(400, "invalid_target", f"resource 必须等于 {self.resource}")
        scopes = [s for s in (q.get("scope") or "project.read").split() if s]
        bad = [s for s in scopes if s not in ALL_SCOPES]
        if bad:
            raise AuthError(400, "invalid_scope", f"未知 scope：{', '.join(bad)}")
        ceiling = (q.get("privacy_ceiling") or self.server_ceiling).lower()
        if ceiling not in PRIVACY_RANK:
            raise AuthError(400, "invalid_request", "privacy_ceiling 必须是 green/amber/red")
        if PRIVACY_RANK[ceiling] > PRIVACY_RANK[self.server_ceiling]:
            ceiling = self.server_ceiling  # 签发上限由服务端身份决定，申请再高也只发到身份上限
        rid = secrets.token_urlsafe(12)
        with self._lock:
            self._pending[rid] = {
                "client_id": client["client_id"], "redirect_uri": redirect_uri,
                "code_challenge": q["code_challenge"], "state": q.get("state", ""),
                "scopes": scopes, "resource": resource, "ceiling": ceiling,
                "project_id": q.get("project_id") or None,
                "participant": q.get("participant_id") or f"agent:{client['client_id']}",
                "exp": time.time() + PENDING_TTL,
            }
        esc = html.escape
        rows = "".join(f"<li><code>{esc(s)}</code></li>" for s in scopes)
        proj = f"<p>绑定项目：<code>{esc(q.get('project_id') or '（不绑定）')}</code></p>"
        return f"""<!doctype html><html lang="zh"><head><meta charset="utf-8">
<title>InkWeave 授权</title></head><body style="font-family:sans-serif;max-width:640px;margin:40px auto">
<h2>InkWeave Hub 授权请求</h2>
<p>客户端 <b>{esc(client['client_name'])}</b>（<code>{esc(client['client_id'])}</code>）请求以下权限：</p>
<ul>{rows}</ul>
<p>资源：<code>{esc(resource)}</code></p>
<p>隐私上限：<b>{esc(ceiling)}</b>（由服务端身份 {esc(self.identity)} 签发，不可自报提高）</p>
{proj}
<p>参与方标识：<code>{esc(q.get('participant_id') or f"agent:{client['client_id']}")}</code></p>
<form method="post" action="/authorize/decision">
<input type="hidden" name="rid" value="{esc(rid)}">
<button name="decision" value="approve" style="padding:8px 20px">批准</button>
<button name="decision" value="deny" style="padding:8px 20px">拒绝</button>
</form>
<p style="color:#888">原型授权服务器：请由运行本服务的人确认。生产部署应接入真实身份提供商。</p>
</body></html>"""

    def authorize_decision(self, form: dict) -> str:
        rid = form.get("rid", "")
        with self._lock:
            req = self._pending.pop(rid, None)
        if not req or req["exp"] < time.time():
            raise AuthError(400, "invalid_request", "授权请求不存在或已过期")
        if form.get("decision") != "approve":
            return _redirect(req["redirect_uri"], {"error": "access_denied", "state": req["state"], "iss": self.issuer})
        code = secrets.token_urlsafe(24)
        with self._lock:
            self._codes[code] = {**req, "code_exp": time.time() + CODE_TTL, "used": False}
        return _redirect(req["redirect_uri"], {"code": code, "state": req["state"], "iss": self.issuer})

    # ------------------------------------------------------------ 令牌端点
    def token_endpoint(self, form: dict) -> dict:
        grant = form.get("grant_type")
        if grant == "authorization_code":
            code = form.get("code", "")
            with self._lock:
                rec = self._codes.get(code)
                if not rec or rec["used"] or rec["code_exp"] < time.time():
                    raise AuthError(400, "invalid_grant", "授权码无效、已使用或已过期")
                if form.get("client_id") != rec["client_id"]:
                    raise AuthError(400, "invalid_grant", "client_id 与授权码不符")
                if form.get("redirect_uri") != rec["redirect_uri"]:
                    raise AuthError(400, "invalid_grant", "redirect_uri 与授权时不符")
                verifier = form.get("code_verifier", "")
                if not verifier or _s256(verifier) != rec["code_challenge"]:
                    raise AuthError(400, "invalid_grant", "PKCE 校验失败")
                if form.get("resource") != self.resource:
                    raise AuthError(400, "invalid_target", "resource 与规范资源 URI 不符")
                rec["used"] = True
            access, claims = self._issue_jwt(
                participant=rec["participant"], scopes=rec["scopes"], ceiling=rec["ceiling"],
                project_id=rec["project_id"], client_id=rec["client_id"], ttl=self.access_ttl)
            refresh = secrets.token_urlsafe(32)
            with self._lock:
                self._refresh[refresh] = {
                    "participant": rec["participant"], "scopes": rec["scopes"], "ceiling": rec["ceiling"],
                    "project_id": rec["project_id"], "client_id": rec["client_id"],
                    "created": time.time(), "revoked": False,
                }
                self._save_state()
            return {"access_token": access, "token_type": "Bearer", "expires_in": self.access_ttl,
                    "refresh_token": refresh, "scope": " ".join(rec["scopes"])}
        if grant == "refresh_token":
            rt = form.get("refresh_token", "")
            with self._lock:
                rec = self._refresh.get(rt)
                if not rec or rec.get("revoked"):
                    raise AuthError(400, "invalid_grant", "refresh_token 无效或已失效")
                if form.get("client_id") and form["client_id"] != rec["client_id"]:
                    raise AuthError(400, "invalid_grant", "client_id 与 refresh_token 不符")
                if form.get("resource") and form["resource"] != self.resource:
                    raise AuthError(400, "invalid_target", "resource 与规范资源 URI 不符")
                rec["revoked"] = True  # 轮换：旧 refresh 立即失效
            access, _ = self._issue_jwt(
                participant=rec["participant"], scopes=rec["scopes"], ceiling=rec["ceiling"],
                project_id=rec["project_id"], client_id=rec["client_id"], ttl=self.access_ttl)
            new_rt = secrets.token_urlsafe(32)
            with self._lock:
                self._refresh[new_rt] = {**rec, "created": time.time(), "revoked": False}
                self._save_state()
            return {"access_token": access, "token_type": "Bearer", "expires_in": self.access_ttl,
                    "refresh_token": new_rt, "scope": " ".join(rec["scopes"])}
        raise AuthError(400, "unsupported_grant_type", "仅支持 authorization_code / refresh_token")

    # ------------------------------------------------------------ MCP 端点（无状态 JSON-RPC）
    def mcp_post(self, headers: dict, query: dict, body: bytes):
        """返回 (status, payload_dict_or_None, extra_headers)。"""
        if any(k in query for k in ("access_token", "token", "bearer")):
            raise AuthError(401, "invalid_token", "token 不允许出现在查询串（仅 Authorization 头）")
        auth = headers.get("authorization", "")
        if not auth.lower().startswith("bearer "):
            raise AuthError(401, "invalid_token", "缺少 Bearer 令牌")
        try:
            claims = self._verify_bearer(auth[7:].strip())
        except ValueError as exc:
            raise AuthError(401, "invalid_token", str(exc))
        self._check_rate(claims.get("sub", "?"))
        try:
            msg = json.loads(body.decode("utf-8"))
        except Exception:
            return 400, {"jsonrpc": "2.0", "id": None,
                         "error": {"code": -32700, "message": "Parse error"}}, {}
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not msg.get("method"):
            return 400, {"jsonrpc": "2.0", "id": (msg or {}).get("id") if isinstance(msg, dict) else None,
                         "error": {"code": -32600, "message": "Invalid Request"}}, {}
        mid = msg.get("id")
        method = msg["method"]
        params = msg.get("params") or {}
        if mid is None:  # notification 不应答
            return 202, None, {}
        mcp_method = headers.get("mcp-method")
        if mcp_method and mcp_method != method:
            return 400, {"jsonrpc": "2.0", "id": mid,
                         "error": {"code": -32600, "message": "Mcp-Method 头与请求方法不一致"}}, {}
        meta = params.get("_meta") or {}
        pv = meta.get("protocolVersion")
        if pv is not None and pv not in SUPPORTED_PROTOCOL_VERSIONS:
            return 200, {"jsonrpc": "2.0", "id": mid,
                         "error": {"code": -32022, "message": f"不支持的协议版本：{pv}",
                                   "data": {"supported": list(SUPPORTED_PROTOCOL_VERSIONS)}}}, {}
        try:
            if method == "tools/call":
                result = self._scoped_call(claims, params)
            elif method in ("resources/list", "resources/templates/list", "resources/read",
                            "prompts/list", "prompts/get"):
                result = self._scoped_resource_call(claims, method, params)
            else:
                result = self._mcp.handle(method, params)
            return 200, {"jsonrpc": "2.0", "id": mid, "result": result}, {}
        except LookupError as exc:
            return 200, {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": str(exc)}}, {}
        except Exception as exc:
            return 200, {"jsonrpc": "2.0", "id": mid,
                         "error": {"code": -32603, "message": f"{type(exc).__name__}: {exc}"}}, {}

    def _scoped_call(self, claims: dict, params: dict) -> dict:
        name = params.get("name", "")
        args = dict(params.get("arguments") or {})
        scopes = set(claims.get("scopes") or [])
        need = TOOL_SCOPES.get(name)
        if need is None:
            text, is_err = f"错误：未知工具：{name}", True
        elif need not in scopes and "admin" not in scopes:
            text, is_err = f"错误：令牌缺少 scope「{need}」，无法调用 {name}", True
        else:
            bound = claims.get("project_id")
            if bound and args.get("project_id") and args["project_id"] != bound:
                text, is_err = "错误：令牌已绑定其他项目，无权访问该项目", True
            else:
                if bound and name != "inkweave_list_projects":
                    args.setdefault("project_id", bound)
                hub = HubMCP(self.store, identity=self.identity)
                hub.ceiling = self._effective_ceiling(claims)
                hub.participant = claims.get("sub") or "mcp-client"
                text, is_err = hub.call_tool(name, args)
                if not is_err and bound and name == "inkweave_list_projects":
                    try:
                        data = json.loads(text)
                        data["projects"] = [p for p in data.get("projects", []) if p.get("id") == bound]
                        text = json.dumps(data, ensure_ascii=False, indent=1)
                    except Exception:
                        pass
        result = {"content": [{"type": "text", "text": text}], "isError": is_err, "resultType": "complete"}
        if not is_err:
            try:
                structured = json.loads(text)
                if isinstance(structured, dict):
                    result["structuredContent"] = structured
            except Exception:
                pass
        return result

    def _resource_hub(self, claims: dict) -> HubMCP:
        hub = HubMCP(self.store, identity=self.identity)
        hub.ceiling = self._effective_ceiling(claims)
        hub.participant = claims.get("sub") or "mcp-client"
        return hub

    def _audit_resource(self, claims: dict, project_id: str | None, action: str, ok: bool,
                        detail: str = "") -> None:
        """Resources/Prompts 与工具面同样落审计；审计失败不影响响应。"""
        try:
            self.store.add_audit(project_id, identity=self.identity, action=action, ok=ok,
                                 participant=claims.get("sub") or "mcp-client", detail=detail)
        except Exception:
            pass

    def _scoped_resource_call(self, claims: dict, method: str, params: dict) -> dict:
        """Resources/Prompts 的令牌门禁：scope 按资源类型强制；项目绑定令牌只能读本项目。

        列表类按令牌 scopes 过滤可见面（不报告隐藏数量）；read/get 缺 scope 或越项目
        返回与「不存在」相同的错误文本，不泄露存在性（与工具面一致）。
        """
        scopes = set(claims.get("scopes") or [])
        bound = claims.get("project_id")
        admin = "admin" in scopes

        def _has(scope: str) -> bool:
            return admin or scope in scopes

        hub = self._resource_hub(claims)
        if method == "resources/list":
            items = [r for r in _resources_for_hub(hub)
                     if _has(RESOURCE_SCOPES[_parse_resource_uri(r["uri"])[0]])
                     and (not bound or r["uri"].startswith(f"inkweave://projects/{bound}/"))]
            return {"resources": items, "ttlMs": RESOURCE_TTL_MS,
                    "cacheScope": "server", "resultType": "complete"}
        if method == "resources/templates/list":
            items = [t for t in sorted(RESOURCE_TEMPLATES, key=lambda t: t["uriTemplate"])
                     if _has(RESOURCE_SCOPES[_template_kind(t["uriTemplate"])])]
            return {"resourceTemplates": items, "ttlMs": LIST_TTL_MS,
                    "cacheScope": "server", "resultType": "complete"}
        if method == "resources/read":
            uri = (params or {}).get("uri", "")
            try:
                kind, p = _parse_resource_uri(uri)
            except ValueError as exc:
                return {"contents": [], "isError": True, "resultType": "complete",
                        "errorText": f"错误：{exc}"}
            if not _has(RESOURCE_SCOPES[kind]):
                return {"contents": [], "isError": True, "resultType": "complete",
                        "errorText": f"错误：找不到资源：{uri}"}
            if bound and p.get("project_id") != bound:
                return {"contents": [], "isError": True, "resultType": "complete",
                        "errorText": f"错误：找不到资源：{uri}"}
            try:
                content = _read_resource(hub, uri)
                self._audit_resource(claims, p.get("project_id"), "mcp:resources/read", True, uri)
                return {"contents": [content], "resultType": "complete"}
            except Exception as exc:
                self._audit_resource(claims, p.get("project_id"), "mcp:resources/read", False, uri)
                return {"contents": [], "isError": True, "resultType": "complete",
                        "errorText": f"错误：{exc}"}
        if method == "prompts/list":
            # 六个模板都只读项目/资料库数据：两读 scope 齐备才列出
            if not (_has("project.read") and _has("library.read")):
                return {"prompts": [], "ttlMs": LIST_TTL_MS, "cacheScope": "server", "resultType": "complete"}
            return {"prompts": sorted(PROMPTS, key=lambda p: p["name"]), "ttlMs": LIST_TTL_MS,
                    "cacheScope": "server", "resultType": "complete"}
        if method == "prompts/get":
            name = (params or {}).get("name", "")
            args = dict((params or {}).get("arguments") or {})
            if not (_has("project.read") and _has("library.read")):
                return {"messages": [], "isError": True, "resultType": "complete",
                        "errorText": f"错误：未知提示模板：{name}"}
            if bound:
                if args.get("project_id") and args["project_id"] != bound:
                    return {"messages": [], "isError": True, "resultType": "complete",
                            "errorText": f"错误：未知提示模板：{name}"}
                args["project_id"] = bound
            try:
                result = _prompt_messages(hub, name, args)
                self._audit_resource(claims, args.get("project_id"), "mcp:prompts/get", True, name)
                return result
            except Exception as exc:
                self._audit_resource(claims, args.get("project_id"), "mcp:prompts/get", False, name)
                return {"messages": [], "isError": True, "resultType": "complete",
                        "errorText": f"错误：{exc}"}
        raise LookupError(f"method not found: {method}")

    # ------------------------------------------------------------ 本机管理员直发能力令牌
    def issue_capability_token(self, *, participant: str, scopes: list[str], ceiling: str | None = None,
                               project_id: str | None = None, ttl: int | None = None) -> dict:
        bad = [s for s in scopes if s not in ALL_SCOPES]
        if bad:
            raise ValueError(f"未知 scope：{', '.join(bad)}（可选：{'/'.join(ALL_SCOPES)}）")
        ceil = (ceiling or self.server_ceiling).lower()
        if ceil not in PRIVACY_RANK:
            raise ValueError("privacy_ceiling 必须是 green/amber/red")
        if PRIVACY_RANK[ceil] > PRIVACY_RANK[self.server_ceiling]:
            ceil = self.server_ceiling  # 服务端身份是硬上限
        token, claims = self._issue_jwt(participant=participant, scopes=scopes, ceiling=ceil,
                                        project_id=project_id, client_id="local-admin",
                                        ttl=ttl or self.access_ttl)
        return {"access_token": token, "token_type": "Bearer", "expires_in": claims["exp"] - claims["iat"],
                "scope": " ".join(scopes), "privacy_ceiling": ceil, "jti": claims["jti"],
                "resource": self.resource, "issuer": self.issuer}

    def revoke_jti(self, jti: str) -> None:
        with self._lock:
            self._revoked.add(jti)
            self._save_state()


# ---------------------------------------------------------------------- HTTP 服务
def _make_handler(app: OAuthApp):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "InkWeaveMCP/" + SERVER_INFO["version"]

        def log_message(self, fmt, *args):  # 静默访问日志（审计在 store.audit_log）
            pass

        def _send(self, status: int, body: bytes, ctype: str, extra: dict | None = None):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, status: int, obj, extra: dict | None = None):
            self._send(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                       "application/json; charset=utf-8", extra)

        def _oauth_error(self, exc: AuthError):
            extra = {}
            if exc.status == 401:
                extra["WWW-Authenticate"] = (
                    f'Bearer resource_metadata="{app.issuer}/.well-known/oauth-protected-resource"')
            if exc.status == 429:
                extra["Retry-After"] = "60"
            self._json(exc.status, {"error": exc.error, "error_description": exc.description}, extra)

        def _query(self) -> dict:
            qs = urllib.parse.urlsplit(self.path).query
            return {k: v[0] for k, v in urllib.parse.parse_qs(qs, keep_blank_values=True).items()}

        def _headers(self) -> dict:
            return {k.lower(): v for k, v in self.headers.items()}

        def _body(self) -> bytes:
            n = int(self.headers.get("Content-Length") or 0)
            if n > MAX_BODY:
                raise AuthError(413, "invalid_request", "请求体过大")
            return self.rfile.read(n) if n else b""

        def _form(self) -> dict:
            raw = self._body().decode("utf-8")
            ctype = (self.headers.get("Content-Type") or "").lower()
            if "application/json" in ctype:
                try:
                    obj = json.loads(raw or "{}")
                    return obj if isinstance(obj, dict) else {}
                except Exception:
                    raise AuthError(400, "invalid_request", "JSON 解析失败")
            return {k: v[0] for k, v in urllib.parse.parse_qs(raw, keep_blank_values=True).items()}

        # ---------------------------------------------------------- GET
        def do_GET(self):
            path = urllib.parse.urlsplit(self.path).path
            try:
                if path == "/healthz":
                    self._json(200, {"ok": True, "server": SERVER_INFO, "identity": app.identity,
                                     "resource": app.resource, "ts": now_iso()})
                elif path == "/.well-known/oauth-authorization-server":
                    self._json(200, app.as_metadata())
                elif path == "/.well-known/oauth-protected-resource":
                    self._json(200, app.resource_metadata())
                elif path == "/authorize":
                    page = app.authorize_page(self._query())
                    self._send(200, page.encode("utf-8"), "text/html; charset=utf-8")
                elif path == "/mcp":
                    self._json(405, {"error": "method_not_allowed",
                                     "error_description": "无状态 HTTP：仅 POST /mcp；SSE 长流属 MVP-D"},
                               {"Allow": "POST"})
                else:
                    self._json(404, {"error": "not_found"})
            except AuthError as exc:
                self._oauth_error(exc)
            except Exception as exc:
                self._json(500, {"error": "server_error", "error_description": str(exc)})

        def do_HEAD(self):
            self.do_GET()

        def do_DELETE(self):
            path = urllib.parse.urlsplit(self.path).path
            if path == "/mcp":
                self._json(405, {"error": "method_not_allowed",
                                 "error_description": "无会话可终止（无状态传输）"}, {"Allow": "POST"})
            else:
                self._json(404, {"error": "not_found"})

        # ---------------------------------------------------------- POST
        def do_POST(self):
            path = urllib.parse.urlsplit(self.path).path
            try:
                if path == "/register":
                    self._json(201, app.register_client(self._form()))
                elif path == "/authorize/decision":
                    location = app.authorize_decision(self._form())
                    self._send(302, b"", "text/plain", {"Location": location})
                elif path == "/token":
                    self._json(200, app.token_endpoint(self._form()))
                elif path == "/mcp":
                    status, payload, extra = app.mcp_post(self._headers(), self._query(), self._body())
                    if payload is None:
                        self._send(status, b"", "text/plain", extra)
                    else:
                        self._json(status, payload, extra)
                else:
                    self._json(404, {"error": "not_found"})
            except AuthError as exc:
                self._oauth_error(exc)
            except Exception as exc:
                self._json(500, {"error": "server_error", "error_description": str(exc)})

    return Handler


def serve_http(store: HubStore, host: str = "127.0.0.1", port: int = DEFAULT_HTTP_PORT,
               identity: str = "cloud", issuer: str | None = None,
               access_ttl: int = ACCESS_TTL_DEFAULT, rate_limit: int = RATE_LIMIT_DEFAULT) -> int:
    app = OAuthApp(store, host=host, port=port, identity=identity, issuer=issuer,
                   access_ttl=access_ttl, rate_limit=rate_limit)
    httpd = ThreadingHTTPServer((host, port), _make_handler(app))
    print(f"[mcp-http] InkWeave Hub {SERVER_INFO['version']} ｜ 身份 {identity}"
          f"（隐私上限 {app.server_ceiling}）｜ 资源 {app.resource}")
    print(f"[mcp-http] 授权服务器元数据 {app.issuer}/.well-known/oauth-authorization-server")
    print(f"[mcp-http] 状态文件 {app.state_path}（签名密钥/客户端/refresh/吊销名单，勿外传）")
    print("[mcp-http] Ctrl+C 停止")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0
