"""单人 Markdown 工作区（Vault 最小版，MVP-A）：导出终稿 → 本地编辑 → 回流为「待审编辑」产物，冲突永不静默覆盖。

边界（如实声明）：
- 只处理终稿（final/article）一个文件；大纲/草稿的导出与双向同步、Obsidian 插件、文件监听守护进程在后续迭代；
- 回流不会改终稿本身：本地编辑被记成新的 `vault/edits` 产物（待人工审阅/合并），终稿仍是权威产物；
- 本地与上游都改过 → 写冲突副本 `final.conflict-<时间>.md`，两边都不覆盖。
"""
from __future__ import annotations

import difflib
import hashlib
import json
import re
from datetime import datetime
from pathlib import Path

from .protocol import CST, now_iso

STATE_DIR = ".inkweave"
STATE_FILE = "state.json"
FRONT_START = "<!-- inkweave:frontmatter"


def _sha(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def _project_dir(vault_dir, project_id: str) -> Path:
    return Path(vault_dir) / "inkweave" / project_id


def _load_state(pdir: Path) -> dict:
    f = pdir / STATE_DIR / STATE_FILE
    if not f.exists():
        return {}
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_state(pdir: Path, state: dict) -> None:
    d = pdir / STATE_DIR
    d.mkdir(parents=True, exist_ok=True)
    (d / STATE_FILE).write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


def _frontmatter(meta: dict) -> str:
    lines = [FRONT_START, json.dumps(meta, ensure_ascii=False, indent=1), "-->"]
    return "\n".join(lines) + "\n\n"


def strip_frontmatter(text: str) -> str:
    """去掉导出时写在前面的 `.inkweave` 元数据块，返回正文（保持其余内容逐字不变）。"""
    if not text.startswith(FRONT_START):
        return text
    end = text.find("-->")
    if end < 0:
        return text
    body = text[end + 3:]
    return body[2:] if body.startswith("\n\n") else body.lstrip("\n")


def _latest_final(store, project_id: str) -> dict | None:
    arts = store.list_artifacts(project_id, "final", latest_only=True)
    for a in arts:
        if a["name"] == "article":
            return store.get_artifact(a["ref"])
    return None


def _para_diff(base: str, edited: str) -> dict:
    a = [p for p in re.split(r"\n\s*\n", base or "") if p.strip()]
    b = [p for p in re.split(r"\n\s*\n", edited or "") if p.strip()]
    sm = difflib.SequenceMatcher(a=a, b=b)
    added = removed = changed = 0
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "insert":
            added += (j2 - j1)
        elif tag == "delete":
            removed += (i2 - i1)
        elif tag == "replace":
            changed += max(i2 - i1, j2 - j1)
    return {"paragraphs_base": len(a), "paragraphs_edited": len(b),
            "added": added, "removed": removed, "changed": changed}


# --------------------------------------------------------------------------- 对外接口
def export_project(store, project_id: str, vault_dir: str | Path) -> dict:
    """把最新终稿导出到 Vault（Markdown + .inkweave 元数据块），并记录基线哈希。"""
    art = _latest_final(store, project_id)
    if not art:
        raise ValueError(f"项目 {project_id} 还没有终稿产物（final/article）：请先运行 demo")
    pdir = _project_dir(vault_dir, project_id)
    pdir.mkdir(parents=True, exist_ok=True)
    body = art["content"] if isinstance(art["content"], str) else json.dumps(art["content"], ensure_ascii=False)
    meta = {"project_id": project_id, "artifact_ref": art["ref"], "artifact_version": art.get("version"),
            "artifact_sha256": _sha(body), "exported_at": now_iso()}
    path = pdir / "final.md"
    path.write_text(_frontmatter(meta) + body, encoding="utf-8")
    state = _load_state(pdir)
    state["final"] = {"ref": art["ref"], "version": art.get("version"), "base_sha256": _sha(body),
                      "exported_at": meta["exported_at"]}
    _save_state(pdir, state)
    return {"path": str(path), "ref": art["ref"], "version": art.get("version"), "sha256": _sha(body)}


def sync_project(store, project_id: str, vault_dir: str | Path, author: str = "human:local") -> dict:
    """把本地编辑回流为 `vault/edits` 待审产物；不覆盖终稿，冲突写副本。"""
    pdir = _project_dir(vault_dir, project_id)
    path = pdir / "final.md"
    state = _load_state(pdir)
    base = state.get("final")
    if not path.exists() or not base:
        raise ValueError(f"Vault 中没有 {project_id} 的导出（请先执行：inkweave vault export --project-id {project_id}）")
    edited = strip_frontmatter(path.read_text(encoding="utf-8"))
    local_sha = _sha(edited)
    art = _latest_final(store, project_id)
    upstream_ref = art["ref"] if art else base["ref"]
    upstream_sha = _sha(art["content"] if art and isinstance(art["content"], str) else "")

    if local_sha == base["base_sha256"]:
        if art and art.get("version") != base.get("version"):
            return {"status": "upstream_ahead", "local_changed": False, "upstream_ref": upstream_ref,
                    "note": "本地未改动，但上游已有更新版本；请重新 export 获取最新终稿（不会自动覆盖你的文件）"}
        return {"status": "unchanged", "local_changed": False, "upstream_ref": upstream_ref}

    diff = _para_diff(art["content"] if art and isinstance(art["content"], str) else "",
                      edited) if upstream_sha == base["base_sha256"] else None

    if art and art.get("version") != base.get("version"):
        # 上游前进 + 本地也有改动 → 冲突：写副本，两边都不覆盖
        ts = datetime.now(CST).strftime("%Y%m%d-%H%M%S")
        cpath = pdir / f"final.conflict-{ts}.md"
        cpath.write_text(edited, encoding="utf-8")
        return {"status": "conflict", "local_changed": True, "conflict_path": str(cpath),
                "base_ref": base["ref"], "upstream_ref": upstream_ref,
                "note": "上游终稿已更新且本地也有修改：已写出冲突副本，请人工合并后重新 export（不静默覆盖任一方）"}

    payload = {"base_ref": base["ref"], "base_version": base.get("version"),
               "base_sha256": base["base_sha256"], "local_sha256": local_sha,
               "diff": diff, "edited_md": edited, "exported_at": base.get("exported_at")}
    rec = store.publish_artifact(
        project_id, "vault", "edits", payload, author or "human:local",
        privacy=(art or {}).get("privacy", "green"),
        parent_ref=base["ref"],
        provenance={"depends_on": [base["ref"]], "base_version": base.get("version"),
                    "base_sha256": base["base_sha256"], "local_sha256": local_sha},
        summary=f"Vault 本地编辑回流：改动 {diff['changed']} / 增 {diff['added']} / 删 {diff['removed']} 段"
                f"（基于 {base['ref']}，待人工审阅合并，未改动终稿）")
    state["final"]["last_edit_ref"] = rec["ref"]
    state["final"]["last_edit_sha256"] = local_sha
    _save_state(pdir, state)
    return {"status": "recorded", "local_changed": True, "edit_ref": rec["ref"], "base_ref": base["ref"],
            "diff": diff, "note": "本地编辑已记为待审产物（vault/edits）；终稿未被改动，合并/合入流程在下一迭代"}
