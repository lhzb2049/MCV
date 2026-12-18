"""证据阶梯：教训的可信度是**分级**的，不能自吹自擂。

借鉴 MisakaNet（Ikalus1988/MisakaNet）的 evidence ladder，**独立实现**、零第三方依赖：

| 等级 | 含义 |
| :--- | :--- |
| `E0` | intake：原始上报，尚未复核 |
| `E1` | reviewed：内容被人或 agent 复核过 |
| `E2` | reproduced：在这个环境里复现过 |
| `E3` | verified：被门禁 / CI 验证过 |
| `E4` | reused：**两个及以上不同使用者**复用过（不能自写） |

三条硬规则：

1. 只能逐级晋级（E0 → E1 → E2 …），不能跳级；
2. `E4` 必须有 ≥2 个**不同 client** 的复用记录，否则最高只能到 `E3`；
3. 每次晋级都留痕（谁、何时、凭什么）。

对应 MCV 的存储：`lessons.jsonl` 保持**只追加**——晋级与复用都写成新条目（`promotion` / `usage`），
不回头改旧行；有效等级由 `mcv/lessons.py` 汇总。
"""

from __future__ import annotations

from typing import Any, Iterable

LEVELS = ("E0", "E1", "E2", "E3", "E4")

LEVEL_MEANING = {
    "E0": "intake：原始上报，未复核",
    "E1": "reviewed：已复核",
    "E2": "reproduced：已复现",
    "E3": "verified：门禁 / CI 验证过",
    "E4": "reused：两个及以上不同使用者复用过",
}

# 能升到 E4 所需的「不同 client 复用」数量。
REUSE_CLIENTS_FOR_E4 = 2


def normalize_level(level: Any) -> str:
    """把任意写法归一成 E0–E4；认不出来就当 E0（最保守）。"""

    text = str(level or "").strip().upper()
    if not text:
        return "E0"
    if text.isdigit():
        text = f"E{text}"
    if text in LEVELS:
        return text
    if text.startswith("E") and text[1:].isdigit():
        index = int(text[1:])
        if 0 <= index <= 4:
            return f"E{index}"
    return "E0"


def level_value(level: Any) -> int:
    """E0→0 … E4→4。"""

    return LEVELS.index(normalize_level(level))


def can_promote(current: Any, target: Any, *, reuse_clients: Iterable[str] = ()) -> tuple[bool, str]:
    """能不能从 current 升到 target。返回 (ok, 理由)。"""

    cur = normalize_level(current)
    tgt = normalize_level(target)
    if level_value(tgt) <= level_value(cur):
        return False, "只能逐级晋级，不能降级或原地不动（当前 {0} → 目标 {1}）".format(cur, tgt)
    if level_value(tgt) > level_value(cur) + 1:
        return False, "不能跳级（当前 {0} → 目标 {1}）".format(cur, tgt)
    if tgt == "E4":
        clients = {str(item).strip() for item in reuse_clients if str(item).strip()}
        if len(clients) < REUSE_CLIENTS_FOR_E4:
            return (
                False,
                "E4 需要至少 {0} 个不同 client 的复用记录，现在只有 {1} 个（{2}）".format(
                    REUSE_CLIENTS_FOR_E4, len(clients), ", ".join(sorted(clients)) or "无"
                ),
            )
    return True, "可从 {0} 晋级到 {1}".format(cur, tgt)


def summarize(lesson: dict[str, Any], *, promotions: Iterable[dict[str, Any]] = (),
              usages: Iterable[dict[str, Any]] = ()) -> dict[str, Any]:
    """汇总一条教训的**有效等级**与证据。"""

    level = normalize_level(lesson.get("level"))
    promo_levels = [normalize_level(item.get("level")) for item in promotions]
    effective = max([level] + promo_levels, key=level_value)
    clients = sorted(
        {
            str(item.get("client") or "").strip()
            for item in usages
            if str(item.get("client") or "").strip()
            and str(item.get("outcome") or "").strip().lower() in {"solved", "partial"}
        }
    )
    return {
        "id": str(lesson.get("id") or ""),
        "level": effective,
        "level_value": level_value(effective),
        "level_meaning": LEVEL_MEANING[effective],
        "declared_level": level,
        "promotions": len(promo_levels),
        "reuse_clients": clients,
        "reuse_client_count": len(clients),
    }


__all__ = [
    "LEVELS",
    "LEVEL_MEANING",
    "REUSE_CLIENTS_FOR_E4",
    "can_promote",
    "level_value",
    "normalize_level",
    "summarize",
]
