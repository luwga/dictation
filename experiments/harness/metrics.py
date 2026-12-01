"""Автоматические метрики качества редактирования.

BLEU/ROUGE для этой задачи плохи: эталон и результат могут честно отличаться
формулировкой, а главные провалы — добавленный факт, потерянная деталь,
испорченный термин — они почти не ловят. Поэтому считаем набор прямых проверок:

- сохранность обязательных терминов (must_keep) и кодов/путей;
- добавленные факты: числа, которых не было в исходнике, и новые смысловые слова;
- потерянные детали: смысловые слова исходника, пропавшие из результата;
- соблюдение запретов датасета (must_not_add);
- длина относительно исходника и эталона (переписал / обрезал);
- пунктуация и заглавные буквы (сделал ли работу вообще);
- остатки слов-паразитов (для natural/formal);
- мусор: пустой ответ, служебные фразы, отказ, повтор инструкции;
- chrF и близость к эталону — как второстепенная метрика, не как главная.

Всё считается на нормализованном тексте; регистр учитывается только там, где
это смысл (латинские термины).
"""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any

# Слова-паразиты и разговорные маркеры: их удаление — не потеря смысла.
FILLERS = (
    "ну", "короче", "вот", "как бы", "типа", "в общем", "значит", "это самое",
    "блин", "ё-моё", "е-мае", "честно говоря", "в принципе", "собственно",
    "так вот", "ну вот", "ага", "эм", "мм", "как-то так", "понимаешь",
    "знаешь", "слушай", "вообще", "просто", "там", "допустим", "кстати",
)

FILLER_WORDS = {word for filler in FILLERS for word in filler.split()}

# Служебные слова: их потеря/появление не считается ни добавлением, ни потерей смысла.
STOPWORDS = set(
    """
    и а но или да же ли бы не ни в во на с со к ко по за из от до для при о об обо
    у через над под перед между без про после до это этот эта эти тот та те
    я ты он она оно мы вы они меня тебя его её их нас вас мне тебе ему ей нам вам
    себя свой своя своё свои мой моя моё мои твой твоя наш наша ваше всё весь вся
    все быть был была было были буду будешь будет будем будете будут есть
    что чтобы как когда где кто чем тот такой такая такие так там тут здесь
    только уже ещё еще очень можно нужно надо если то же вообще
    """.split()
)

# Окончания для грубого стемминга: лемматизатор тут не нужен, нам важны
# пропорции, а не точные слова.
ENDINGS = sorted(
    """
    ами ями ого его ому ему ыми ими ая яя ое ее ые ие ий ый ой ей ия ие ию
    ии ов ев ах ях ам ям ом ем ой ей ую юю ая яя oe а я о е ы и у ю й ь
    """.split(),
    key=len,
    reverse=True,
)

_WORD = re.compile(r"[а-яёa-z0-9]+(?:[._\-/\\:][а-яёa-z0-9]+)*", re.I)
_LATIN_TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9_.\-/#:]*")
_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
_CODEISH = re.compile(
    r"(?:[A-Za-z]:\\[^\s,;]+|--?[a-z][a-z0-9\-]{1,}|[A-Za-z_][A-Za-z0-9_]*\(|"
    r"[a-z_]+\.(?:py|txt|json|wav|md)\b|pip install[^\s,;]*|git [a-z\-]+|docker [a-z]+)",
    re.I,
)


def stem(word: str) -> str:
    low = word.lower().replace("ё", "е")
    if len(low) <= 4:
        return low
    for ending in ENDINGS:
        if len(low) - len(ending) >= 3 and low.endswith(ending):
            return low[: -len(ending)]
    return low


def normalize(text: str) -> str:
    """Нижний регистр, ё→е, схлопнутые пробелы, без пунктуации на краях."""
    low = text.replace("ё", "е").replace("Ё", "Е").lower()
    low = re.sub(r"[^\w\s\\/.\-+,:]", " ", low)
    return re.sub(r"\s+", " ", low).strip()


def words(text: str) -> list[str]:
    return [match.group(0) for match in _WORD.finditer(text)]


def content_stems(text: str) -> set[str]:
    stems = set()
    for word in words(text):
        low = word.lower().replace("ё", "е")
        if low in STOPWORDS or low in FILLER_WORDS:
            continue
        if len(low) <= 1:
            continue
        stems.add(stem(low))
    return stems


def count_fillers(text: str) -> int:
    low = normalize(text)
    total = 0
    for filler in FILLERS:
        total += len(re.findall(rf"(?<!\w){re.escape(filler)}(?!\w)", low))
    return total


def chrF(reference: str, output: str, max_n: int = 6, beta: float = 2.0) -> float:
    """Символьный chrF: устойчивее к перестановкам, чем BLEU, но тоже вторичен."""
    ref = normalize(reference)
    out = normalize(output)
    if not ref or not out:
        return 0.0
    scores = []
    for n in range(1, max_n + 1):
        ref_grams = Counter(ref[i : i + n] for i in range(max(0, len(ref) - n + 1)))
        out_grams = Counter(out[i : i + n] for i in range(max(0, len(out) - n + 1)))
        overlap = sum((ref_grams & out_grams).values())
        if not overlap:
            scores.append(0.0)
            continue
        precision = overlap / max(1, sum(out_grams.values()))
        recall = overlap / max(1, sum(ref_grams.values()))
        scores.append(
            (1 + beta**2) * precision * recall / max(1e-9, beta**2 * precision + recall)
        )
    return sum(scores) / len(scores)


def similarity(reference: str, output: str) -> float:
    """Доля общих символьных последовательностей: 1.0 — совпало дословно."""
    ref = normalize(reference)
    out = normalize(output)
    if not ref or not out:
        return 0.0
    if ref == out:
        return 1.0
    grams = lambda text: {text[i : i + 4] for i in range(max(0, len(text) - 3))}
    ref_grams, out_grams = grams(ref), grams(out)
    if not ref_grams or not out_grams:
        return 0.0
    return len(ref_grams & out_grams) / len(ref_grams | out_grams)


def _punct_stats(text: str) -> dict[str, int]:
    return {
        "periods": text.count("."),
        "commas": text.count(","),
        "questions": text.count("?"),
        "colons": text.count(":"),
        "dashes": len(re.findall(r"\s[—–-]\s", text)),
    }


CAP_SENTENCE = re.compile(r"(?:^|[.!?]\s+)([а-яёa-z])")


def sentence_start_lower(text: str) -> int:
    return len(CAP_SENTENCE.findall(text))


BAD_META = (
    "конечно", "вот исправленный", "исправленный текст", "отредактированный текст",
    "как ии", "как языковая модель", "не могу", "извините", "я не могу",
    "вот ваш текст", "готовый текст", "исходный текст",
    "i cannot", "i'm sorry", "i can't", "as an ai", "here is the", "here's the",
    "sure, here", "the user mentioned", "i need to check",
)


def latin_share(text: str) -> float:
    """Доля латинских букв среди всех букв: ловит перевод на английский."""
    latin = sum(1 for char in text if "a" <= char.lower() <= "z")
    cyrillic = sum(1 for char in text if "а" <= char.lower() <= "я" or char.lower() == "ё")
    total = latin + cyrillic
    return latin / total if total else 0.0


def looks_mangled(output: str, raw: str) -> dict[str, bool]:
    low = output.strip().lower()
    out_latin = latin_share(output)
    raw_latin = latin_share(raw)
    return {
        "empty": not output.strip(),
        "meta_text": any(marker in low for marker in BAD_META),
        "same_as_raw": normalize(output) == normalize(raw),
        "markdown": "```" in output or output.lstrip().startswith(("#", "- ", "* ")),
        "escaped": "\\n" in output and "\n" not in raw,
        # Русский текст, вернувшийся латиницей, — перевод, а не редактура.
        "translated": raw_latin < 0.35 and out_latin > 0.55,
        "latin_share": round(out_latin, 3),
        "raw_latin_share": round(raw_latin, 3),
    }


def compute(case: dict[str, Any], output: str, raw: str | None = None) -> dict[str, Any]:
    """Метрики одного результата. `raw` по умолчанию берётся из кейса."""
    raw_text = case["raw"] if raw is None else raw
    reference = case.get("reference") or ""
    mode = case.get("mode", "")

    out_words = words(output)
    raw_stems = content_stems(raw_text)
    out_stems = content_stems(output)

    kept = [term for term in case.get("must_keep") or [] if term.lower() in output.lower()]
    kept_exact = [term for term in case.get("must_keep") or [] if term in output]
    lost = [term for term in case.get("must_keep") or [] if term.lower() not in output.lower()]

    forbidden = [term for term in case.get("must_not_add") or [] if term.lower() in output.lower()]

    raw_numbers = set(_NUMBER.findall(raw_text))
    out_numbers = set(_NUMBER.findall(output))
    numbers_added = sorted(out_numbers - raw_numbers)
    numbers_lost = sorted(raw_numbers - out_numbers)

    # Латиница: технические термины из исходника должны остаться в исходном написании.
    raw_latin = {tok for tok in _LATIN_TOKEN.findall(raw_text) if len(tok) > 1}
    out_latin = {tok for tok in _LATIN_TOKEN.findall(output)}
    latin_lost = sorted(raw_latin - out_latin)

    # Код и пути: почерневшие от форматирования места — типичный провал LLM.
    raw_code = {match.group(0) for match in _CODEISH.finditer(raw_text)}
    out_code = {match.group(0) for match in _CODEISH.finditer(output)}
    code_lost = sorted(raw_code - out_code)

    new_stems = out_stems - raw_stems
    dropped_stems = raw_stems - out_stems

    out_len = max(1, len(output))
    raw_len = max(1, len(raw_text))
    ref_len = max(1, len(reference))

    punct_out = _punct_stats(output)

    return {
        "must_keep_total": len(case.get("must_keep") or []),
        "must_keep_kept": len(kept),
        "must_keep_kept_exact": len(kept_exact),
        "must_keep_lost": lost,
        "must_keep_recall": round(len(kept) / max(1, len(case.get("must_keep") or [])), 3),
        "must_keep_recall_exact": round(len(kept_exact) / max(1, len(case.get("must_keep") or [])), 3),
        "forbidden_hits": forbidden,
        "forbidden_count": len(forbidden),
        "numbers_added": numbers_added,
        "numbers_lost": numbers_lost,
        "latin_lost": latin_lost,
        "code_total": len(raw_code),
        "code_lost": code_lost,
        "new_word_ratio": round(len(new_stems) / max(1, len(out_stems)), 3),
        "dropped_word_ratio": round(len(dropped_stems) / max(1, len(raw_stems)), 3),
        "new_words": sorted(new_stems)[:20],
        "dropped_words": sorted(dropped_stems)[:20],
        "len_vs_raw": round(out_len / raw_len, 3),
        "len_vs_ref": round(out_len / ref_len, 3),
        "chars": out_len,
        "words": len(out_words),
        "fillers_raw": count_fillers(raw_text),
        "fillers_out": count_fillers(output),
        "fillers_left": count_fillers(output) - 0,
        "punct": punct_out,
        "has_terminal_punct": bool(punct_out["periods"] or punct_out["questions"]),
        "starts_upper": bool(output[:1].isupper()),
        "all_lower": output == output.lower() and output != output.upper(),
        "lower_sentence_starts": sentence_start_lower(output),
        "chrf": round(chrF(reference, output), 3) if reference else None,
        "ref_similarity": round(similarity(reference, output), 3) if reference else None,
        **looks_mangled(output, raw_text),
        "mode": mode,
    }


def aggregate(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Сводка по всем прогонам модели: средние и суммы, разложенные по режимам."""
    if not rows:
        return {}

    def mean(values: list[float]) -> float:
        clean = [value for value in values if value is not None]
        return round(sum(clean) / len(clean), 4) if clean else 0.0

    def summarize(group: list[dict[str, Any]]) -> dict[str, Any]:
        metrics = [row["metrics"] for row in group if row.get("metrics")]
        if not metrics:
            return {}
        return {
            "runs": len(metrics),
            "must_keep_recall": mean([m["must_keep_recall"] for m in metrics]),
            "must_keep_recall_exact": mean([m["must_keep_recall_exact"] for m in metrics]),
            "forbidden_total": sum(m["forbidden_count"] for m in metrics),
            "runs_with_forbidden": sum(1 for m in metrics if m["forbidden_count"]),
            "numbers_added_total": sum(len(m["numbers_added"]) for m in metrics),
            "runs_with_numbers_added": sum(1 for m in metrics if m["numbers_added"]),
            "latin_lost_total": sum(len(m["latin_lost"]) for m in metrics),
            "code_lost_total": sum(len(m["code_lost"]) for m in metrics),
            "new_word_ratio": mean([m["new_word_ratio"] for m in metrics]),
            "dropped_word_ratio": mean([m["dropped_word_ratio"] for m in metrics]),
            "len_vs_raw": mean([m["len_vs_raw"] for m in metrics]),
            "len_vs_ref": mean([m["len_vs_ref"] for m in metrics]),
            "fillers_raw": mean([m["fillers_raw"] for m in metrics]),
            "fillers_out": mean([m["fillers_out"] for m in metrics]),
            "has_terminal_punct_rate": mean([1.0 if m["has_terminal_punct"] else 0.0 for m in metrics]),
            "starts_upper_rate": mean([1.0 if m["starts_upper"] else 0.0 for m in metrics]),
            "all_lower_rate": mean([1.0 if m["all_lower"] else 0.0 for m in metrics]),
            "lower_sentence_starts": mean([m["lower_sentence_starts"] for m in metrics]),
            "chrf": mean([m["chrf"] for m in metrics]),
            "ref_similarity": mean([m["ref_similarity"] for m in metrics]),
            "empty_rate": mean([1.0 if m["empty"] else 0.0 for m in metrics]),
            "meta_rate": mean([1.0 if m["meta_text"] else 0.0 for m in metrics]),
            "translated_rate": mean([1.0 if m["translated"] else 0.0 for m in metrics]),
            "unchanged_rate": mean([1.0 if m["same_as_raw"] else 0.0 for m in metrics]),
            "wall_s_mean": mean([row["wall_s"] for row in group]),
            "tok_per_s_mean": mean([row["tok_per_s"] for row in group]),
        }

    by_mode: dict[str, Any] = {}
    modes = sorted({row["mode"] for row in rows})
    for mode in modes:
        by_mode[mode] = summarize([row for row in rows if row["mode"] == mode])

    by_category: dict[str, Any] = {}
    for category in sorted({row.get("category") or "" for row in rows} - {""}):
        by_category[category] = summarize([row for row in rows if row.get("category") == category])

    return {"overall": summarize(rows), "by_mode": by_mode, "by_category": by_category}
