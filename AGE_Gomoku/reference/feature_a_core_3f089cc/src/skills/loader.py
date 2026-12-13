"""Dynamic Skill Library loader with persistence and atomic snapshot/rollback.

动态技能库加载器：负责解析带类 YAML frontmatter 的 Markdown 战术技能卡，
支持落盘保存（供 RSI 进化循环自动改写技能）以及原子快照/回滚（供验证门控回退）。
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from src.common.schemas import SkillDoc

__author__ = "Member B (Skills & Tactical Puzzles)"

DEFAULT_LIBRARY_DIR = Path(__file__).resolve().parent / "library"

_FRONTMATTER_RE = re.compile(r"^\s*---\s*\r?\n(.*?)\r?\n---\s*(?:\r?\n)?(.*)$", re.DOTALL)


def _strip_quotes(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and ((value[0] == '"' and value[-1] == '"') or (value[0] == "'" and value[-1] == "'")):
        return value[1:-1].strip()
    return value


def _parse_triggers(raw_value: str) -> List[str]:
    text = raw_value.strip()
    if not text:
        return []
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1]
    items = [_strip_quotes(part) for part in text.split(",")]
    return [item for item in items if item]


def parse_skill_markdown(raw_text: str, file_path: str = "", default_id: str = "") -> SkillDoc:
    """Parse a Markdown skill document with YAML-like frontmatter into a SkillDoc.

    解析包含 frontmatter 的技能 Markdown 文本，提取元数据与正文。
    """
    meta: Dict[str, object] = {}
    body = raw_text.strip()

    match = _FRONTMATTER_RE.match(raw_text)
    if match:
        header_text, body_text = match.group(1), match.group(2)
        body = body_text.strip()
        current_list_key: Optional[str] = None
        for raw_line in header_text.splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("-") and current_list_key is not None:
                item = _strip_quotes(line[1:].strip())
                if item:
                    meta.setdefault(current_list_key, [])
                    if isinstance(meta[current_list_key], list):
                        meta[current_list_key].append(item)
                continue
            current_list_key = None
            if ":" not in line:
                continue
            key, val = line.split(":", 1)
            key = key.strip().lower()
            val = val.strip()
            if key == "triggers":
                if not val:
                    meta["triggers"] = []
                    current_list_key = "triggers"
                else:
                    meta["triggers"] = _parse_triggers(val)
            else:
                meta[key] = _strip_quotes(val)

    skill_id = str(meta.get("id") or default_id or Path(file_path).stem).strip()
    title = str(meta.get("title") or skill_id).strip()
    version = str(meta.get("version") or "1.0").strip()

    triggers_raw = meta.get("triggers", [])
    if isinstance(triggers_raw, list):
        triggers = [str(t).strip() for t in triggers_raw if str(t).strip()]
    else:
        triggers = _parse_triggers(str(triggers_raw))

    priority_raw = meta.get("priority", 50)
    try:
        priority = int(str(priority_raw).strip())
    except ValueError:
        priority = 50

    return SkillDoc(
        skill_id=skill_id,
        title=title,
        version=version,
        triggers=triggers,
        priority=priority,
        content=body,
        file_path=str(file_path),
    )


def format_skill_markdown(doc: SkillDoc) -> str:
    """Serialize a SkillDoc back into canonical Markdown with frontmatter.

    将 SkillDoc 序列化为规范的 frontmatter + Markdown 正文，确保 RSI 改写后格式稳定。
    """
    triggers_str = ", ".join(doc.triggers)
    header = (
        "---\n"
        f"id: {doc.skill_id}\n"
        f"title: {doc.title}\n"
        f"version: {doc.version}\n"
        f"triggers: [{triggers_str}]\n"
        f"priority: {int(doc.priority)}\n"
        "---\n"
    )
    body = doc.content.strip()
    return f"{header}{body}\n" if body else header


class SkillLibrary:
    """Filesystem-backed dynamic tactical skill library.

    文件系统驱动的动态战术技能库：
    - `load_all()` / `reload()`：加载与热重载全部 `.md` 技能文件；
    - `get(skill_id)`：按技能 ID 获取 `SkillDoc`；
    - `save_skill_content(...)`：原子落盘修改技能正文与版本，服务 RSI 迭代；
    - `snapshot()` / `restore(...)`：对技能库目录做完整快照与原子回滚。
    """

    def __init__(self, library_dir: Optional[str] = None) -> None:
        self.library_dir: Path = Path(library_dir).resolve() if library_dir else DEFAULT_LIBRARY_DIR
        self._skills: Dict[str, SkillDoc] = {}
        self.load_all()

    def load_all(self) -> Dict[str, SkillDoc]:
        """Load all `*.md` skill documents from `library_dir`."""
        loaded: Dict[str, SkillDoc] = {}
        if self.library_dir.exists() and self.library_dir.is_dir():
            for md_path in sorted(self.library_dir.glob("*.md")):
                raw_text = md_path.read_text(encoding="utf-8")
                doc = parse_skill_markdown(raw_text, file_path=str(md_path), default_id=md_path.stem)
                loaded[doc.skill_id] = doc
        self._skills = loaded
        return dict(self._skills)

    def reload(self) -> Dict[str, SkillDoc]:
        """Clear cached skills and reload everything from disk."""
        self._skills.clear()
        return self.load_all()

    def get(self, skill_id: str) -> Optional[SkillDoc]:
        """Return a SkillDoc by `skill_id`, or None if not found."""
        if not self._skills:
            self.load_all()
        return self._skills.get(skill_id)

    def list_skills(self) -> List[SkillDoc]:
        """Return all loaded skills sorted by descending priority, then skill_id."""
        if not self._skills:
            self.load_all()
        return sorted(self._skills.values(), key=lambda s: (-s.priority, s.skill_id))

    def save_skill_content(
        self,
        skill_id: str,
        new_content: str,
        new_version: Optional[str] = None,
    ) -> SkillDoc:
        """Persist updated markdown body (and optional version) for an existing skill.

        将修改后的技能正文（及可选版本号）以原子替换方式写回磁盘，并刷新内存缓存。
        """
        if not self._skills:
            self.load_all()
        if skill_id not in self._skills:
            raise KeyError(f"Skill '{skill_id}' not found in {self.library_dir}")

        existing = self._skills[skill_id]
        updated = SkillDoc(
            skill_id=existing.skill_id,
            title=existing.title,
            version=str(new_version).strip() if new_version is not None else existing.version,
            triggers=list(existing.triggers),
            priority=existing.priority,
            content=new_content.strip(),
            file_path=existing.file_path or str(self.library_dir / f"{existing.skill_id}.md"),
        )

        target_path = Path(updated.file_path)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        serialized = format_skill_markdown(updated)
        self._atomic_write(target_path, serialized)
        self._skills[skill_id] = updated
        return updated

    def snapshot(self) -> Dict[str, str]:
        """Capture an exact raw-text snapshot of every `.md` file in `library_dir`.

        返回 `{filename: raw_markdown_text}` 快照字典，用于 RSI 门控失败时的无损回滚。
        """
        snap: Dict[str, str] = {}
        if self.library_dir.exists() and self.library_dir.is_dir():
            for md_path in sorted(self.library_dir.glob("*.md")):
                snap[md_path.name] = md_path.read_text(encoding="utf-8")
        return snap

    def restore(self, snapshot: Dict[str, str]) -> None:
        """Atomically restore `library_dir` to a previously captured snapshot and reload.

        将目录恢复至 `snapshot()` 捕获时的精确状态（还原已修改文件并清理多余文件），随后热重载。
        """
        self.library_dir.mkdir(parents=True, exist_ok=True)
        expected_filenames = set()

        for key, raw_text in snapshot.items():
            filename = key if key.endswith(".md") else f"{key}.md"
            expected_filenames.add(filename)
            target_path = self.library_dir / filename
            self._atomic_write(target_path, raw_text)

        for md_path in list(self.library_dir.glob("*.md")):
            if md_path.name not in expected_filenames:
                md_path.unlink()

        self.reload()

    @staticmethod
    def _atomic_write(target_path: Path, content: str) -> None:
        tmp_path = target_path.with_suffix(target_path.suffix + ".tmp")
        tmp_path.write_text(content, encoding="utf-8")
        os.replace(str(tmp_path), str(target_path))
