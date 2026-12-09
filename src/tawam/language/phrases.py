"""Grounded sentence shapes in English, Arabic and Chinese.

SPDX-License-Identifier: Apache-2.0

An answer to "how late are the orders?" is a sentence with two numbers in it. The model is
allowed to phrase that sentence, but when it cannot -- the usual case, and the designed one
-- a deterministic template says it instead. This module holds those templates.

Two decisions worth stating:

*The slots are placeholders, not values.*  A template is written with ``{a}`` and ``{b}``
where the figures go; they are filled with ``{fact:<key>}`` tokens and only then rendered by
``LanguagePort.render``, so the same rule holds on the fallback path as on the model path:
code substitutes every number.

*The translations are written here rather than fetched.*  There is no translation service in
the dependency set and no network in the preview sandbox, and a sentence the twin composes
about its own numbers must not be a call to a model. These are short, reviewed strings.
"""

from __future__ import annotations

from typing import Any

#: shape -> language -> sentence with ``{a}``/``{b}`` slots for placeholders.
SHAPES: dict[str, dict[str, str]] = {
    "late": {
        "en": "The simulation predicts on-time share at {a} with a mean cycle time of {b} hours.",
        "ar": "يتوقّع النموذج أن نسبة التسليم في الموعد {a}، بمتوسط زمن دورة {b} ساعة.",
        "zh": "仿真预测准时交付率为 {a}，平均周期时间为 {b} 小时。",
    },
    "cost": {
        "en": "Cash runway stands at {a} days and the ratio in question is {b}.",
        "ar": "مدى استمرار النقد يبلغ {a} يوماً، والنسبة المعنيّة {b}.",
        "zh": "现金可用月数为 {a} 天，相关比率为 {b}。",
    },
    "stock": {
        "en": "Inventory cover is {a} days of demand, with {b} stockouts in the window.",
        "ar": "تغطية المخزون {a} يوماً من الطلب، وعدد حالات النفاد {b} خلال الفترة.",
        "zh": "库存可供 {a} 天需求，期间缺货 {b} 次。",
    },
    "machine": {
        "en": "Machine availability is {a} against plan; the newest condition reading is {b}.",
        "ar": "توفّر الآلات {a} مقابل الخطة؛ وأحدث قراءة للحالة {b}.",
        "zh": "设备可用率为 {a}（相对计划），最新状态读数为 {b}。",
    },
    "supplier": {
        "en": "Supplier on-time delivery is {a} over the window.",
        "ar": "التسليم في الموعد من المورّد {a} خلال الفترة.",
        "zh": "供应商准时交付率为 {a}。",
    },
    "one": {
        "en": "The twin holds {a} for this office.",
        "ar": "يحتفظ التوأم بالقيمة {a} لهذا المكتب.",
        "zh": "该办公室的指标为 {a}。",
    },
    "refused": {
        "en": "The simulation is disabled for advice on {a}: it was wrong on this "
              "figure in the last period under review. No prediction is offered until a "
              "later period calibrates and validates.",
        "ar": "المحاكاة معطّلة عن تقديم المشورة بشأن {a}: لقد أخطأت في هذه القيمة خلال "
              "الفترة الأخيرة قيد المراجعة. لا يُقدَّم أي تنبؤ حتى تُعاير فترة لاحقة وتُتحقَّق.",
        "zh": "仿真已停止就 {a} 提供建议：上一复审期该指标预测有误。在后续时段完成校准与"
              "验证之前，不予提供任何预测。",
    },
    "none": {
        "en": "The twin holds no measured figure that answers this question yet.",
        "ar": "لا يحتفظ التوأم بأي قيمة مقيسة تجيب على هذا السؤال بعد.",
        "zh": "该孪生体目前尚无可用数据回答此问题。",
    },
}

#: Keywords that choose a shape, in every language the UI offers.
KEYWORDS: dict[str, tuple[str, ...]] = {
    "late": ("late", "delay", "تأخر", "تأخير", "متأخر", "延迟", "延误", "迟到"),
    "cost": ("cost", "money", "cash", "runway", "تكلفة", "نقد", "سيولة", "成本", "现金", "资金"),
    "stock": ("stock", "inventory", "مخزون", "库存", "存货"),
    "machine": ("machine", "maintenance", "breakdown", "آلة", "صيانة", "أعطال",
                "设备", "维护", "故障"),
    "supplier": ("supplier", "vendor", "مورد", "مورّد", "供应商"),
}

#: Direction of the script, so a client does not have to guess.
DIRECTION = {"ar": "rtl", "en": "ltr", "zh": "ltr"}


def shape_for(question: str) -> str:
    """Pick the sentence shape by keyword. Boring on purpose: no model decides the topic."""
    text = question.lower()
    for shape, words in KEYWORDS.items():
        if any(word in text for word in words):
            return shape
    return "one"


def compose(shape: str, language: str, slots: list[str]) -> str:
    """Fill a shape's slots with ``{fact:...}`` tokens, keeping the language."""
    table = SHAPES.get(shape) or SHAPES["one"]
    template = table.get(language) or table["en"]
    for index, token in enumerate(slots):
        template = template.replace("{" + "ab"[index] + "}", token)
    # Any slot the caller could not fill becomes prose, not a dangling brace.
    return _strip_unfilled(template)


def _strip_unfilled(text: str) -> str:
    for slot in ("{a}", "{b}"):
        text = text.replace(f" and {slot}", "").replace(f" {slot}", "")
    return text


def available(shape: str) -> list[str]:
    return sorted((SHAPES.get(shape) or {}).keys())


def check_all_shapes_are_translated() -> list[str]:
    """Every shape must have the same languages. Used by the tests and by the harness."""
    problems: list[str] = []
    for shape, table in SHAPES.items():
        for language in ("en", "ar", "zh"):
            if not table.get(language):
                problems.append(f"{shape} has no {language} sentence")
        placeholders = {lang: table[lang].count("{a}") + table[lang].count("{b}")
                        for lang in table}
        if len(set(placeholders.values())) > 1:
            problems.append(f"{shape} does not carry the same slots in every language: "
                            f"{placeholders}")
    return problems


def first_kpi_named(facts: dict[str, Any]) -> str | None:
    rows = sorted(key for key in facts if key.startswith("kpi:"))
    return rows[0] if rows else None
