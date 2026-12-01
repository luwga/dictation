# Эксперименты: выбор модели-редактора

Изолированная песочница для задачи 13. В приложение (`dictation.py`) ничего
отсюда не подключено.

Итог и выводы — в [REPORT.md](REPORT.md). Рубрика оценки — [RUBRIC.md](RUBRIC.md).

## Что здесь лежит

```
experiments/
  REPORT.md              итог: таблицы, примеры, рекомендации
  RUBRIC.md              критерии оценки глазами (зафиксированы до прогона)
  edit_service.py        модуль-кандидат на интеграцию (пока не подключён)
  dataset/
    cases.json           70 кейсов, 10 категорий
    validate.py          проверка контракта датасета
    README.md            как собран датасет, источники, лицензии
  research/
    candidates.json      каталог 33 моделей с лицензиями и размерами
    candidates.md        то же с вердиктами «тестировать / нет»
    datasets.md          публичные датасеты и почему они не подошли
    sources.md           ссылки на каждый факт
  harness/
    prompts.py           промпты и режимы (6 вариантов инструкций)
    runner.py            прогон модели по датасету с замерами
    metrics.py           автоматические метрики
    score.py             сводка по сохранённым прогонам
    report_table.py      печать таблиц для отчёта
    review.py            вывод результатов рядом для оценки глазами
    measure.py           быстрый замер VRAM/RAM/скорости
    fetch.py             скачивание с Hugging Face
    fetch_modelscope.py  скачивание с ModelScope (зеркало, работает быстрее)
    fetch_ms.ps1         скачивание кусками через curl (самый надёжный путь)
  results/
    *.jsonl              сырые прогоны (по строке на генерацию)
    scored/              прогоны с посчитанными метриками
    aggregate.json       сводка по моделям, режимам и категориям
    summary.csv          плоская таблица для сравнения
    resources.json       замеры VRAM/RAM по моделям
    human_scores.json    оценки глазами по рубрике
  logs/                  журналы прогонов и скачиваний
```

## Как воспроизвести

Скачать модель (сеть до HF из этой точки нестабильна, поэтому зеркало):

```powershell
powershell -ExecutionPolicy Bypass -File experiments\harness\fetch_ms.ps1 -Only "Qwen/Qwen3-1.7B"
```

Прогнать по датасету:

```powershell
$env:HF_HOME = "$PWD\.hf-cache"
.\.venv\Scripts\python.exe -X utf8 -m experiments.harness.runner `
    --model ".models\ms\Qwen--Qwen3-1.7B" `
    --modes clean,natural,polish,formal,developer `
    --prompt detailed `
    --out experiments\results\qwen3-1.7b__chat__detailed.jsonl
```

Посчитать метрики и сводку:

```powershell
.\.venv\Scripts\python.exe -X utf8 -m experiments.harness.score --apply-terms
.\.venv\Scripts\python.exe -X utf8 -m experiments.harness.report_table --resources --modes
```

Посмотреть глазами:

```powershell
.\.venv\Scripts\python.exe -X utf8 -m experiments.harness.review --mode clean --cases it_terms-01,asr_errors-02
```

## Важные технические грабли, уже наступленные

- **SAGE-large нельзя переводить в fp16 после переноса на GPU**: вырождается в
  повтор запятых. В fp32 и pe-fp16-при-загрузке считает нормально. Приложение
  держит SAGE в fp32, стенд по умолчанию тоже.
- **Qwen3 включает «thinking» по умолчанию**. Стенд передаёт
  `enable_thinking=False`; иначе модель пишет рассуждения и это не диктовка.
- **ModelScope режет скорость**, если в запросе есть `-C -` (докачка),
  `--speed-limit` или браузерный User-Agent: с ними ~1 МБ/с, без них 20–80 МБ/с.
  Рвётся длинная загрузка через 15–90 с, поэтому качаем кусками по 256 МБ.
- **HF CDN из этой сети не работает** для больших файлов (TLS EOF), а
  `hf-mirror.com` редиректит на тот же недоступный CDN.
- **`dictation.py` при импорте** тянет tkinter и создаёт пути кэша — для
  `score.py --apply-terms` это терпимо, но в тестах лучше подменять `APPDATA`.
