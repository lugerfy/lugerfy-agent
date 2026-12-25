from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .config import HubConfig


@dataclass(frozen=True)
class CustomSkillResult:
    name: str
    skill_path: Path
    description: str


def _slugify_skill(name: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", name.strip()).strip("-").lower()
    if not slug:
        raise ValueError("Skill 名称不能为空，请使用英文/数字/短横线，例如 my-hub-mentor 或 italy-copilot。")
    return slug


def create_custom_skill(
    config: HubConfig,
    name: str,
    description: str,
    project: str = "",
    target_level: str = "L2",
    include_feishu_search: bool = True,
    auto_frame: bool = True,
    extra_instructions: str = "",
) -> CustomSkillResult:
    """
    Create a user-named custom Skill in framework/core/skills/custom/<name>/SKILL.md.
    When invoked inside ANY business workspace (Antigravity / Codex / WorkBuddy),
    this Skill directs the Agent to search both the local Personal Hub & Personal Feishu
    Knowledge Base for reusable cases/solutions/redlines and automatically lay out the
    current step's engineering framework.
    """
    slug = _slugify_skill(name)
    desc = description.strip() or (
        f"调用个人知识中台与飞书知识库检索历史案例、好方案和防错红线，并按 {target_level} 标尺自动梳理当前工作区步骤框架。"
    )
    skill_dir = config.core_skills_dir / "custom" / slug
    skill_dir.mkdir(parents=True, exist_ok=True)
    skill_path = skill_dir / "SKILL.md"

    cli_abs = str((config.framework_root / "cli.py").resolve())
    redlines_abs = str((config.index_dir / "redlines.md").resolve())
    feishu_flag = " --include-feishu" if include_feishu_search else ""
    project_clause = f" --project {project.strip()}" if project.strip() else ""
    project_label = project.strip() or "全项目通用"

    frame_section = ""
    if auto_frame:
        frame_section = (
            f"2. **自动化梳理当前步骤框架（对照 `{target_level}` 三档完备度标尺）**：\n"
            f"   - 结合检索到的历史案例、好方案与红线，先不要盲目写代码，立即向用户输出一份清晰结构：\n"
            f"     1. **当前阶段目标与输入输出契约**（明确做什么 / 不做什么）；\n"
            f"     2. **可复用的历史案例与好方案**（列出命中的本地中台或飞书文档链接及可借鉴点）；\n"
            f"     3. **必须避开的防错红线**（命中的 `redlines.md` 条目与空态边界检查点）；\n"
            f"     4. **本步执行框架与模块拆解**（按「先定框架 → 建最小主线 → 扩模块」给出 3~5 步可验收行动清单）。\n"
        )

    extra_block = f"\n## 用户自定义补充要求\n{extra_instructions.strip()}\n" if extra_instructions.strip() else ""

    content = (
        f"---\n"
        f"name: {slug}\n"
        f"description: {desc}\n"
        f"category: custom\n"
        f"version: 1.0.0\n"
        f"project_scope: \"{project_label}\"\n"
        f"target_level: \"{target_level}\"\n"
        f"---\n\n"
        f"# 自定义中台协作技能：`{slug}`\n\n"
        f"> **定位**：在任意业务工作区中随时呼出本技能，零侵入检索个人知识中台与个人飞书知识库中的历史案例、好方案和防错红线，并自动梳理当前步骤的执行框架。\n\n"
        f"## 适用场景\n"
        f"- 适用范围：**{project_label}**（目标工程完备档位：`{target_level}`）。\n"
        f"- 当你在业务工作区开工前、拆模块、卡壳找历史方案，或需要梳理当前步骤框架时随时调用。\n\n"
        f"## 标准执行步骤\n"
        f"1. **检索中台与飞书知识库（找案例、找好方案、查红线）**：\n"
        f"   - 先只读薄红线索引：`{redlines_abs}`。\n"
        f"   - 针对用户当前任务的核心关键词，执行中台联合检索命令（只读，不修改当前业务仓库）：\n"
        f"     ```powershell\n"
        f"     python \"{cli_abs}\" search \"<当前任务关键词>\"{project_clause}{feishu_flag}\n"
        f"     ```\n"
        f"   - 若命中高相关历史案例、吸收总图或错题，只读对应文件或引用其飞书链接作为参考依据。\n"
        f"{frame_section}"
        f"3. **零侵入沉淀回流（阶段收尾）**：\n"
        f"   - 严禁向当前业务代码仓库写入中台配置文件。\n"
        f"   - 阶段完成产出新方案或新错题后，提示用户将脱敏文档上传至个人飞书知识库（由中台看板统一吸收），或投递到 `vault/inbox/`。\n"
        f"{extra_block}\n"
        f"## 可观察验收条件\n"
        f"- [ ] 已检索个人中台与飞书知识库，明确列出“命中了哪些可用案例/红线”或“未命中原因”。\n"
        f"- [ ] 在动手改代码前，已输出清晰、可验收的当前步骤框架与边界检查点。\n"
        f"- [ ] 未对当前业务工作区造成任何配置文件污染。\n"
    )
    skill_path.write_text(content, encoding="utf-8")
    return CustomSkillResult(name=slug, skill_path=skill_path, description=desc)


def export_custom_skill_to_clis(
    config: HubConfig,
    skill_name: str,
    targets: list[str],
    dry_run: bool = True,
) -> list[dict[str, str]]:
    """
    Export a single custom (or core) skill directly to global CLI skill directories
    so it can be invoked in ANY workspace without touching business repos.
    Supported targets: 'codex' (~/.codex/skills/<name>/SKILL.md),
                       'antigravity' (~/.gemini/antigravity/skills/<name>/SKILL.md).
    """
    slug = _slugify_skill(skill_name)
    matches = [p for p in config.core_skills_dir.rglob("SKILL.md") if p.parent.name == slug]
    if not matches:
        raise FileNotFoundError(f"未找到名为 `{slug}` 的 Skill。")
    src = matches[0]
    home = Path.home()

    dest_map = {
        "codex": home / ".codex" / "skills" / slug / "SKILL.md",
        "antigravity": home / ".gemini" / "antigravity" / "skills" / slug / "SKILL.md",
    }
    plan: list[dict[str, str]] = []
    content = src.read_text(encoding="utf-8")

    for t in targets:
        if t not in dest_map:
            continue
        dst = dest_map[t]
        if not dry_run:
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_text(content, encoding="utf-8")
        plan.append(
            {
                "cli": t,
                "source": str(src),
                "target": str(dst),
                "applied": "false" if dry_run else "true",
            }
        )
    return plan
