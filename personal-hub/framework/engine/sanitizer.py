from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import HubConfig
from .frontmatter import MarkdownDocument


PLACEHOLDER_PREFIX = "REPLACE_WITH_"


@dataclass(frozen=True)
class SanitizeViolation:
    file_path: Path
    line_number: int
    rule_id: str
    message: str
    snippet: str


class SanitizerGate:
    """Hard sanitization gate blocking sensitive content before leaving local vault."""

    def __init__(self, regex_rules: list[dict[str, Any]], forbidden_keywords: list[str]) -> None:
        self.compiled_regex: list[tuple[str, str, re.Pattern[str]]] = [
            (r["id"], r.get("description", r["id"]), re.compile(r["pattern"]))
            for r in regex_rules
        ]
        self.forbidden_keywords = [
            kw for kw in forbidden_keywords if kw and not kw.startswith(PLACEHOLDER_PREFIX)
        ]

    @classmethod
    def from_config(cls, config: HubConfig) -> "SanitizerGate":
        regex_rules: list[dict[str, Any]] = []
        forbidden_keywords: list[str] = []

        for path in (config.framework_sanitize_rules_path, config.private_sanitize_rules_path):
            if not path.exists():
                continue
            data = json.loads(path.read_text(encoding="utf-8"))
            regex_rules.extend(data.get("regex_rules", []))
            forbidden_keywords.extend(data.get("forbidden_keywords", []))

        return cls(regex_rules=regex_rules, forbidden_keywords=forbidden_keywords)

    def check_document(self, file_path: Path, doc: MarkdownDocument) -> list[SanitizeViolation]:
        violations: list[SanitizeViolation] = []

        if doc.meta.get("sanitized") is not True:
            violations.append(
                SanitizeViolation(
                    file_path=file_path,
                    line_number=1,
                    rule_id="SANITIZED_FLAG_REQUIRED",
                    message="Frontmatter 必须显式声明 sanitized: true 才允许同步出本地。",
                    snippet=f"sanitized: {doc.meta.get('sanitized')}",
                )
            )

        for idx, line in enumerate(doc.raw.splitlines(), start=1):
            for rule_id, desc, pattern in self.compiled_regex:
                match = pattern.search(line)
                if match:
                    violations.append(
                        SanitizeViolation(
                            file_path=file_path,
                            line_number=idx,
                            rule_id=rule_id,
                            message=f"命中脱敏规则 [{desc}]",
                            snippet=match.group(0)[:60],
                        )
                    )
            lower_line = line.lower()
            for kw in self.forbidden_keywords:
                if kw.lower() in lower_line:
                    violations.append(
                        SanitizeViolation(
                            file_path=file_path,
                            line_number=idx,
                            rule_id="FORBIDDEN_KEYWORD",
                            message=f"命中私有敏感词黑名单 [{kw}]",
                            snippet=kw,
                        )
                    )
        return violations
