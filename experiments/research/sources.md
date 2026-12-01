# Источники утверждений

Собрано: 2026-12-01. Для каждой ссылки указано, что именно она подтверждает. Всё, что я не проверял, сведено в конец файла отдельным списком — там честные «не установлено», а не догадки.

---

## 0. Методика: как получены цифры

Основной источник фактов — машиночитаемый API Hugging Face, а не текст карточек.

| Что | Endpoint | Что даёт |
|---|---|---|
| Метаданные модели | `https://huggingface.co/api/models/<repo>` | `sha` (commit), `cardData.license`, `gated`, `tags`, `pipeline_tag`, список файлов |
| Точные размеры | `https://huggingface.co/api/models/<repo>?blobs=true` | `siblings[].size` — **точные байты** каждого файла весов |
| Число параметров | `https://huggingface.co/api/models/<repo>?full=true` | `safetensors.total` и разбивка по dtype (`BF16`/`F16`/`F32`) |
| Контекст/архитектура | `https://huggingface.co/<repo>/raw/main/config.json` | `max_position_embeddings`, `architectures`, `torch_dtype`, `num_hidden_layers`, наличие `auto_map` |
| Карточка | `https://huggingface.co/<repo>/raw/main/README.md` | заявления о языке, лицензия в YAML, quirks, таблицы метрик |
| Датасеты | `https://huggingface.co/api/datasets/<repo>` | лицензия, размер, `gated` |
| Поиск | `https://huggingface.co/api/models?search=<q>&sort=downloads` | обнаружение специализированных моделей |

`revision` в `candidates.json` — это поле `sha` из ответа API, то есть реальный commit. Ни один байт весов и ни одно число параметров не выдуманы; где число получено арифметикой (пересчёт fp32 → fp16), это помечено в JSON.

Отдельно: у **gated**-моделей Google (`google/gemma-3-1b-it`, `google/gemma-3-4b-it`) запросы `config.json` и `README.md` возвращают **401 Unauthorized** без принятия лицензии. Это само по себе является доказательством gating. Карточки Gemma при этом видны на веб-странице — оттуда и взяты заявления о контексте и языках.

---

## 1. Модели: карточки и метаданные

### Qwen
- `Qwen/Qwen3-0.6B` — https://huggingface.co/Qwen/Qwen3-0.6B , `sha` c1899de289a04d12100db370d81485cdf75e47ca. Подтверждает: Apache-2.0, 28 слоёв, ctx 40960, «100+ languages» **без** русского, `enable_thinking=True` по умолчанию, `KeyError: 'qwen3'` при transformers<4.51.
- `Qwen/Qwen3-1.7B` — https://huggingface.co/Qwen/Qwen3-1.7B , `sha` 70d244cc86ccca08cf5af4e1e306ecf908b1ad5e.
- `Qwen/Qwen3-4B` — https://huggingface.co/Qwen/Qwen3-4B , `sha` 1cfa9a7208912126459214e8b04321603b3df60c.
- `Qwen/Qwen3-4B-Instruct-2507` — https://huggingface.co/Qwen/Qwen3-4B-Instruct-2507 , `sha` cdbee75f17c01a7cc42f958dc650907174af0554. Подтверждает: «supports only non-thinking mode and does not generate `<think></think>` blocks», ctx 262 144, Apache-2.0.
- `Qwen/Qwen3-4B-GGUF` — https://huggingface.co/Qwen/Qwen3-4B-GGUF , `sha` bc640142c66e1fdd12af0bd68f40445458f3869b. Официальные Q4_K_M 2 497 280 256 / Q5_K_M / Q8_0.
- `Qwen/Qwen3-0.6B-GGUF` (`sha` 23749fefcc72300e3a2ad315e1317431b06b590a) и `Qwen/Qwen3-1.7B-GGUF` (`sha` 90862c4b9d2787eaed51d12237eafdfe7c5f6077) — **только Q8_0**, 639 446 688 и 1 834 426 016 байт.
- `Qwen/Qwen2.5-0.5B-Instruct` — https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct , `sha` 7ae557604adf67be50417f59c2c2f167def9a775. Подтверждает: «Multilingual support for over 29 languages, including … Russian …» при `language: en` в YAML.
- `Qwen/Qwen2.5-1.5B-Instruct` — `sha` 989aa7980e4cf806f80c7fef2b1adb7bc71aa306.
- `Qwen/Qwen2.5-3B-Instruct` — https://huggingface.co/Qwen/Qwen2.5-3B-Instruct , `sha` aa8e72537993ba99e69dfaafa59ed015b17504d1. Подтверждает: `license=other`, `license_name=qwen-research`.
- `Qwen/Qwen2.5-3B-Instruct/blob/main/LICENSE` — https://huggingface.co/Qwen/Qwen2.5-3B-Instruct/blob/main/LICENSE . **Первоисточник запрета:** «FOR NON-COMMERCIAL PURPOSES ONLY», «If you are commercially using the Materials, you shall request a license from us», требование notice-файла и требование писать «Built with Qwen» при обучении на материалах.

### Gemma
- `google/gemma-3-1b-it` — https://huggingface.co/google/gemma-3-1b-it , `sha` dcc83ea841ab6100d6b47a070329e1ba4cf78752. Метаданные: `gated=manual`, `license=gemma`, `extra_gated_prompt` = «To access Gemma on Hugging Face, you’re required to review and agree to Google’s usage license… click below. Requests are processed immediately.»
- `google/gemma-3-4b-it` — https://huggingface.co/google/gemma-3-4b-it , `sha` 093f9f388b31de276ce2de164bdc2081324b9767. `pipeline_tag=image-text-to-text`, архитектура `Gemma3ForConditionalGeneration`.
- Карточка Gemma 3 (видна на странице) — подтверждает: **128K контекст для 4B/12B/27B и 32K для 1B**, выход 8192, «multilingual support in over 140 languages», обучение на данных «in over 140 languages», мультиязычные бенчмарки (MGSM, Global-MMLU-Lite, WMT24++, FloRes, XQuAD, ECLeKTic, IndicGenBench) — **ни одного ru-числа**, и оговорка «A limitation of our evaluations was they included only English language prompts».
- **Gemma Terms of Use** — https://ai.google.dev/gemma/terms (Last modified: April 1, 2026). Подтверждает по коммерческому использованию:
  - запрета на коммерческое использование **нет**: §2.2 разрешает use/reproduce/modify/Distribute при соблюдении условий; §3.3 — «Google claims no rights in Outputs you generate using Gemma»;
  - но есть **обязательства при распространении** (§3.1): включить use restrictions из §3.2 в своё соглашение, передать получателям копию этого Agreement, помечать изменённые файлы, приложить Notice-файл с текстом «Gemma is provided under and subject to the Gemma Terms of Use found at gemma.ai/resources/terms»;
  - §3.2 — запрещено использовать в целях из **Gemma Prohibited Use Policy** (https://ai.google.dev/gemma/prohibited-use/) и в нарушение закона;
  - Google оставляет за собой право удалённо ограничивать использование при нарушении.
  - Побочно из той же страницы: для **Gemma 4** действует отдельная лицензия Apache-2 (https://gemma.ai/resources/apache-2/) — это лид на будущее, сами модели Gemma 4 я не проверял.
- GGUF для Gemma (третьи лица, официальных нет): `ggml-org/gemma-3-1b-it-GGUF` (`sha` f9c28bcd85737ffc5aef028638d3341d49869c27, Q4_K_M 806 058 240), `unsloth/gemma-3-4b-it-GGUF` (`sha` 5a3566e716d80f709ed7b79817eaf7733d2a1fce, Q4_K_M 2 489 894 016).

### Российские LLM
- `Vikhrmodels/Vikhr-Qwen-2.5-0.5b-Instruct` — https://huggingface.co/Vikhrmodels/Vikhr-Qwen-2.5-0.5b-Instruct , `sha` 9f827ac4ff36bed1fc6a6d5a41148e2bebb2301e. Подтверждает: Apache-2.0, `language: [ru, en]`, обучение на GrandMaster-PRO-MAX, «в 4 раза эффективнее базовой модели», torch_dtype float16.
- `Vikhrmodels/Vikhr-Qwen-2.5-0.5B-instruct-GGUF` — `sha` a2bc2797ec4dd39dd99f20a92f7a05a71c8122bf. GGUF **от самого вендора**, Q4_K_M 397 543 680.
- `T-Bank-AI/T-lite-instruct-0.1` — https://huggingface.co/T-Bank-AI/T-lite-instruct-0.1 , `sha` d346cb648c2e302461edfe72528f1999d2ef88b5. Подтверждает: `license` в метаданных **отсутствует**, `language: ru`, ctx 8192, LlamaForCausalLM, 32 слоя, предупреждение «not intended as a ready-to-use conversational assistant… responsibility… lies entirely with those who choose to deploy it», бенчмарки Russian Arena / ru-arena-general.
- `T-Bank-AI/T-lite-instruct-0.1/blob/main/LICENSE` — https://huggingface.co/T-Bank-AI/T-lite-instruct-0.1/blob/main/LICENSE . **Файл содержит текст WTFPL v2** («DO WHAT THE FUCK YOU WANT TO PUBLIC LICENSE, Version 2, December 2004»), 475 символов. Это факт о содержимом файла; является ли он лицензией на веса — не установлено (см. раздел 4).
- `t-tech/T-lite-it-2.1` — https://huggingface.co/t-tech/T-lite-it-2.1 , `sha` d125c970c553de58fcee3c937d5e4867d4a448d8. Подтверждает: **Apache-2.0**, `language: ru`, Qwen3-архитектура (36 слоёв, ctx 40960), «higher Russian text generation throughput enabled by optimized tokenizer», «Outperforms Qwen3-8B in tool calling», бенчмарки Ru Arena Hard / ruIFeval / ruBFCL / enBFCL / Tau2 / ACEBench.
- `t-tech/T-lite-it-2.1-GGUF` — `sha` fc10186e59064c2e74f59c3d5dbce233931b3b81. Официальные GGUF, Q4_K_M 5 027 750 240.
- Habr про T-pro 2.0 / T-lite 2.1 (ссылка из карточки): https://habr.com/ru/companies/tbank/articles/979650/ — детали обучения.
- `RefalMachine/RuadaptQwen3-4B-Instruct` — https://huggingface.co/RefalMachine/RuadaptQwen3-4B-Instruct , `sha` 684adcaf873c3befcac5629804151a606a1b2d57, Apache-2.0, `language: [ru, en]`, 4 007 937 536 параметров. GGUF: `RefalMachine/RuadaptQwen3-4B-Instruct-GGUF` (`sha` 0cf4a934b379b3d070116164aaa6e5db1c7d4198, 16 файлов).

### Корректоры и пунктуаторы
- `ai-forever/sage-fredt5-distilled-95m` — https://huggingface.co/ai-forever/sage-fredt5-distilled-95m , `sha` ed51b4a46603931380951a3d8456685c9215864f. Подтверждает: MIT, `language: ru`, «corrects spelling and punctuation errors and typos by bringing all the words in the text to the norm of the Russian language», корпус из русской Википедии и **транскриптов русских видео**, метрики F1 по 4 датасетам (RUSpellRU 78.9/83.6/93.5 против gpt-4 64.0/83.2/90.9), config: d_model 512, 8 слоёв, vocab 50364, `max_length: 256`.
- `ai-forever/sage-fredt5-large` — https://huggingface.co/ai-forever/sage-fredt5-large , `sha` 5a7a9960c8f0743eec57fa2fc8c034cc1dc8326a. d_model 1024, 24 слоя, `_name_or_path: ai-forever/FRED-T5-large`.
- `ai-forever/FRED-T5-large-spell` — https://huggingface.co/ai-forever/FRED-T5-large-spell , `sha` c76b9d2db3c2dadda020fcc52b5ee5460be06018. Подтверждает: MIT, prefix «Исправь: », F1 RUSpellRU **49.2** против gpt-4 63.9 и Yandex.Speller 69.5, то есть модель слабее Sage.
- `ai-forever/FRED-T5-1.7B` — https://huggingface.co/ai-forever/FRED-T5-1.7B , `sha` fbff67a8b062bb34656fe27794b7874b63f54db8. Apache-2.0, `language: ru`, русский корпус 300 GB, RSG. Только `pytorch_model.bin` 6 961 671 585 байт.
- `ai-forever/FRED-T5-large` — `sha` 6e975f28be6e77dc3a3d5d6854bccd0a1dc2bbe9.
- `ai-forever/sage-mt5-large` — https://huggingface.co/ai-forever/sage-mt5-large , `sha` ab7807052d9728547c97270408cccd9c605af897. MIT, `language: [ru, en]`, 1 229 581 312 параметров.
- **Препринт FRED-T5** (архитектура и обучение, ссылка из карточек): https://arxiv.org/abs/2309.10931 — «A Family of Pretrained Transformer Language Models for Russian».
- **SAGE, EACL 2024** (метод генерации синтетических ошибок): https://aclanthology.org/2024.findings-eacl.10/
- **Метод синтетических ошибок, Dialogue 2023** (ссылка из карточек): https://www.dialog-21.ru/media/5914/martynovnplusetal056.pdf
- **Библиотека SAGE**: https://github.com/ai-forever/sage . Подтверждает: `AvailableCorrectors.sage_fredt5_distilled_95m`, `T5ModelForSpellingCorruption`, метрики через `ruspelleval`/`errant`, и цифры для RUSpellRU: `SPELL_F1 70.17, PUNCT_F1 83.56, CASE_F1 93.47, YO_F1 56.84` (обратите внимание: SPELL_F1 в библиотеке 70.17, а в карточке модели в таблице по колонкам Pr/Rec/F1 — 78.9; это разные агрегации, при сравнении надо брать одну и ту же).
- `bond005/ruT5-ASR` — https://huggingface.co/bond005/ruT5-ASR , `sha` 09d44b1c9746aed71ba8c8e7149ba163a07c431a. Подтверждает: Apache-2.0, `language: ru`, «trained to correct errors in the ASR output (in particular, output of Wav2Vec2-Large-Ru-Golos)», база ruT5-base, WER-таблица (Golos Crowd 10.14→9.42, Farfield 20.35→17.99, CV 18.55→11.60, **RuLS 21.87→23.77, Voxforge 27.08→40.48**), и **код с `res.lower()`, вырезанием пунктуации и `replace('ё','е')`**.
- `bond005/ruT5-ASR-large` — https://huggingface.co/bond005/ruT5-ASR-large , `sha` d134c333baa0a24835b24dd90579a772ac9aee59. Подтверждает: Apache-2.0, «correct errors, **restore punctuation and capitalization** in the ASR output», база ruT5-large, наличие `GenerationConfig` в репозитории, примеры восстановления пунктуации и «в двадцать два раза» → «в 22 раза».
- `Den4ikAI/rut5_base_asr_error_correction` — https://huggingface.co/Den4ikAI/rut5_base_asr_error_correction , `sha` df1323ffe46df340a413b404448ccb13af0528fb. MIT, «Обучена на 10 мегабайтах данных размеченных vosk_model_ru_0.22_small».
- `UrukHan/t5-russian-spell` — https://huggingface.co/UrukHan/t5-russian-spell , `sha` 9f6acf7c1ace5137dcacb5d2d1f21cec3d312c69. **Лицензии нет ни в метаданных, ни в YAML.** `task_prefix = "Spell correct: "`, `MAX_INPUT = 256`.
- `RUPunct/RUPunct_big` — https://huggingface.co/RUPunct/RUPunct_big , `sha` d05f73afd84b57a45b83238c35b866bc625fe247. MIT, `language: ru`, «самая большая модель из семейства», 13 486 загрузок, код инференса с 33 метками (`LOWER_/UPPER_/UPPER_TOTAL_` × знаки, включая `MNOGOTOCHIE`, `TIRE`, `DVOETOCHIE`), config: bert, 12 слоёв, hidden 768, max_pos 512.
- `RUPunct/RUPunct_small` — `sha` 97aa9196b313e931424a5401fa42bc69dd15acd9, 3 слоя, hidden 312, max_pos 2048.
- `kontur-ai/sbert_punc_case_ru` — https://huggingface.co/kontur-ai/sbert_punc_case_ru , `sha` f778dc6c63bb0ec235a220488862509810e54583. Apache-2.0, `language: ru`, «модель разработана для восстановления текста после распознавания речи, поэтому работает со строками в нижнем регистре», обучение на «текстовых расшифровках интервью», 12 классов = (3+1 знака) × 3 регистра, установка `pip install git+https://huggingface.co/kontur-ai/sbert_punc_case_ru`, `inference: false`, config: 24 слоя, hidden 1024, float16.
- `Horizon-Labs/punctuation-restoration-small` — https://huggingface.co/Horizon-Labs/punctuation-restoration-small , `sha` 23399c0377ed6202a3b8a79265087db6f92bafc8. Apache-2.0, 88 языков включая `ru`, ModernBert 22 слоя / hidden 384 / max_pos 8192, 140 643 846 параметров, ONNX quantized 268 414 381 байт, скрипты `punctuate.py`, `code/punct/*`, `eval/*`.
  - **Числа по русскому** — https://huggingface.co/Horizon-Labs/punctuation-restoration-small/raw/main/eval/speech_asr_text.json : для `rus_Cyrl` в режиме `@asr` punct_f1 0.8397 / 0.8414 / 0.8445 / 0.8475 по четырём чекпойнтам, case_f1 0.6204 / 0.6228 / 0.8039 / 0.8072; `whisper_native` на том же: punct_f1 0.8579, case_f1 0.8141; в режиме `@clean` punct_f1 0.9185–0.9257, case_f1 0.9291–0.9319.
- `melsmm/Spell-Corrector-RU-4B` — https://huggingface.co/melsmm/Spell-Corrector-RU-4B , `sha` c388d555bce65ec414b8514c654c2858dd0f7f19. Apache-2.0, `language: ru`, база `RefalMachine/RuadaptQwen3-4B-Instruct`, LoRA r=32 alpha=64 смержена, промпт «Исходный текст: … Отредактируй исходный текст, исправив ошибки.», `temperature=0.1, top_p=0.7`, **метрики F1 на 4 датасетах с прямым сравнением с `sage-fredt5-large`**, заявление «~в 6 раз быстрее» через vLLM (45 с против 284 с на 2008 примерах), признание «уступает SAGE по орфографии на ряде доменов».
- Проект melsmm (код, ноутбуки, полные таблицы): https://github.com/melsmm/llm-spell-corrector
- `MRNH/mbart-russian-grammar-corrector` — https://huggingface.co/MRNH/mbart-russian-grammar-corrector , `sha` ac79828d3ab0a57dbc4543244e00c9e081741f8b. **Лицензии нет**, метрик нет, в примере кода английское предложение и неинициализированная переменная.
- `Prosto19/qwen-russian-gec-lora` — https://huggingface.co/Prosto19/qwen-russian-gec-lora , `sha` 85ca2f2d5cf9276db3ca4ec678c5b0a73dec7a18. Подтверждает: «Experimental / DON'T SHIP», exact match 0/20 → 6/20 → 3/20 (Q4), SHA-256 файла `eff44839a9e6a0e568afaaa6bfd33d019ecd61116769fe72eacbd3b6dc649b95`, 986 045 248 байт. Авторский репозиторий: https://github.com/Prosto19/qwen-russian-gec-lora
- `Yalmess/t5-asr-correction-ru` — https://huggingface.co/Yalmess/t5-asr-correction-ru , `sha` 222ca59b6a10269756cb11999d5f3f45cb20bb7d. Пустая автогенерённая карточка.
- `cointegrated/rut5-small-normalizer` — https://huggingface.co/cointegrated/rut5-small-normalizer , `sha` e8b8b9093503603eee9f2ebc7dd581675b4d211a. MIT, denoising autoencoder, `do_sample=True` с 5 вариантами.
- `sergeyzh/BERTA` — https://huggingface.co/sergeyzh/BERTA , `sha` 914c8c8aed14042ed890fc2c662d5e9e66b2faa7. **Подтверждает, что это НЕ корректор:** `pipeline_tag: sentence-similarity`, дистилляция `ai-forever/FRIDA` в `sergeyzh/LaBSE-ru-turbo`, все метрики — ruMTEB (STS/PI/NLI/SA/TI/classification/clustering/retrieval).

### Кванты третьих лиц (для оценки отдельного риска доверия)
- `unsloth/Qwen3-0.6B-GGUF` — `sha` 50968a4468ef4233ed78cd7c3de230dd1d61a56b (Q4_K_M 396 705 472).
- `unsloth/Qwen3-1.7B-GGUF` — `sha` d7f544eead698dbd1f15126ef60b45a1e1933222 (Q4_K_M 1 107 409 472).
- `unsloth/Qwen3-4B-Instruct-2507-GGUF` — `sha` a06e946bb6b655725eafa393f4a9745d460374c9 (Q4_K_M 2 497 281 120).
- `bartowski/Qwen_Qwen3-4B-Instruct-2507-GGUF` — `sha` ae44f08e1392f39c0e474af10c3ff8355c8b6688.
- `DmitryDB/sage-fredt5-distilled-95m-GGUF` — `sha` 23e5f9c0c1c732b3f2e1a4b81f49e25d30fbcf8d, единственный файл Q8_0 105 088 000 байт.
- **Отрицательный результат:** `Qwen/Qwen3-4B-Instruct-2507-GGUF` **не существует** — API отдаёт 401. Значит, официальной конвертации 2507 в GGUF нет, все кванты этой модели сторонние.

### llama.cpp на Windows
- https://github.com/ggml-org/llama.cpp/releases — релиз `b12870` содержит **38 ассетов, из них 14 win-сборок**, включая `llama-b12870-bin-win-cpu-arm64.zip` и `cudart-llama-bin-win-cuda-13.5-x64.zip` (а также cuda-12.4). Подтверждает: готовые Windows-бинари существуют, CUDA-сборки есть. Замечание про «latest»: запрос `/releases/latest` отдал тег `v1.1.0` с одним ассетом `nightly-tag.txt` — это не сборка, поэтому за факт брал именно `b12870`.

---

## 2. Датасеты

- `ai-forever/spellcheck_punctuation_benchmark` — https://huggingface.co/datasets/ai-forever/spellcheck_punctuation_benchmark . **MIT**, ru, 10K<n<100K, теги `spellcheck`/`russian`. Подмножества RUSpellRU / MultidomainGold / MedSpellChecker / GitHubTypoCorpusRu описаны в карточках SAGE.
- `alexanderpl/ru_gec_v1` — https://huggingface.co/datasets/alexanderpl/ru_gec_v1 . **Apache-2.0**, ru, 100K<n<1M, **707 261** пара, формат Alpaca (`input`/`output`/`instruction`='Lec.'/`source`), домены включают **техническую документацию**, список типов ошибок.
- `p1746-lingua/ru-gec-v1` — **Apache-2.0**, 100K<n<1M, **gated: manual**.
- `dreuxx26/russian_gec` — **CC-BY-4.0**, 10K<n<100K.
- `melsmm/spell-correction-ru` — https://huggingface.co/datasets/melsmm/spell-correction-ru . **Apache-2.0**, 100K<n<1M; `synth_spell_correction_1m` (~1M через SAGE: SBSC/CharAug/WordAug) + `spell_correction_30k` (~30k реальных пар).
- **RULEC-GEC** — https://github.com/arozovskaya/RULEC-GEC . **CC BY-SA 4.0**, M2-формат, learner Russian, типизированные ошибки (`Орфография`, `Сущ.:Падеж`, `Лексика:замена`, `Пунктуация`…). Цитирование: Rozovskaya & Roth, TACL 2018.
- `SberDevices/Golos` — https://huggingface.co/datasets/SberDevices/Golos . **Лицензия: не установлено** — в метаданных HF поля license нет, cardData пустая.
- `bond005/rulibrispeech` — **лицензия не указана** в метаданных. Использован как негативный контроль (WER ухудшался).
- `google/fleurs` — **CC-BY-4.0** (и в `cardData.license`, и в теге `license:cc-by-4.0`), 10K<n<100K. Используется в eval-скриптах Horizon-Labs для замера пунктуации на выходе ASR.
- `mozilla-foundation/common_voice_17_0` — **лицензия в метаданных HF пустая → не установлено** (фактическая лицензия Mozilla — CC0, но в этом каталоге не подтверждена).

### Научные работы по оценке русской GEC
- **LORuGEC** (Dialogue 2025) — https://dialogue-conf.org/wp-content/uploads/2025/04/SorokinANasyrovaR.052.pdf . Подтверждает: первый rule-annotated корпус русской GEC, 48 правил, 348 предложений для валидации. **Лицензия и ссылка на сам датасет не установлены.**
- **Multi-Reference Benchmarks for Russian GEC** (EACL 2024) — https://aclanthology.org/2024.eacl-long.76/ . Мульти-референсные бенчмарки на базе двух существующих single-reference наборов.
- **What Aggregate Scores Hide: Per-Rule Evaluation of Russian GEC** (BEA 2026) — https://aclanthology.org/2026.bea-1.32.pdf . Про то, что агрегатный F0.5 скрывает различия между типами ошибок у русской GEC.

---

## 3. Что я проверил и что это дало (сводка отрицательных результатов)

Отрицательные результаты тоже ценны — они сэкономили время:

1. **`sergeyzh/BERTA` — не корректор.** Проверка карточки показала embedding-модель. Её часто ставят рядом с SAGE, и это готовая ловушка.
2. **`Qwen/Qwen3-4B-Instruct-2507-GGUF` не существует** (401) — официальных GGUF для лучшей 4B-модели Qwen нет.
3. **`Qwen2.5-3B-Instruct` — не Apache, а qwen-research с прямым запретом коммерческого использования.** Внутри одной линейки Qwen2.5 лицензии разные (0.5B/1.5B — Apache, 3B — нет): проверять надо каждую модель, а не «семейство».
4. **У `T-Bank-AI/T-lite-instruct-0.1` в метаданных лицензии нет вообще**, а лежащий LICENSE — WTFPL v2.
5. **`https://github.com/RussianNLP/ruGEC` и `https://github.com/RussianNLP/CEDR` — 404.** Оба адреса часто подразумеваются как источник датасетов RuGEC/CEDR; их не существует по этим путям. Поэтому в `datasets.md` RuGEC представлен через HF-упаковку `alexanderpl/ru_gec_v1` и `p1746-lingua/ru-gec-v1`, а не через GitHub.
6. **Официальных GGUF нет** у sage-fredt5-*, FRED-T5-*, bond005/*, RUPunct, kontur, melsmm — для этих семейств путь llama.cpp закрыт.
7. **Ни одна из 33 моделей не требует `trust_remote_code`** — в конфигах нет `auto_map`. Единственное исключение по духу (не по механизму) — `kontur-ai/sbert_punc_case_ru`, требующая `pip install` своего пакета.

---

## 4. Не установлено (честно, без догадок)

- **Контекст `google/gemma-3-4b-it`** — 128K заявлено в карточке Gemma 3 для 4B/12B/27B, но именно `config.json` этой модели отдаётся 401. В `candidates.json` стоит 131072 со ссылкой на карточку, а не на конфиг.
- **`auto_map` / точный `torch_dtype` для Gemma** — недоступны: `/raw/main/config.json` → 401.
- **Карточка `RefalMachine/RuadaptQwen3-4B-Instruct`** — прочитал только метаданные и то, что о ней пишет карточка `melsmm`. Собственных заявлений о качестве не проверял, поэтому ctx = `null`.
- **Точный размер Q4_K_M у `RefalMachine/RuadaptQwen3-4B-Instruct-GGUF`** — в репозитории 16 GGUF-файлов, я снял только sha и общий объём; в JSON стоит приблизительная величина с явной пометкой.
- **Лицензия библиотеки `ai-forever/sage`** — в карточках моделей написано, что код под Apache-2.0, но сам репозиторий я не открывал для проверки файла LICENSE.
- **Лицензии `SberDevices/Golos`, `bond005/rulibrispeech`, Common Voice, SOVA RuDevices** — в метаданных HF отсутствуют; фактические лицензии этих корпусов я не подтверждал.
- **Лицензия и адрес датасета LORuGEC** — из статьи не извлекал.
- **Лицензия `T5-large-spell`** (английская модель ai-forever) — не проверял, в каталог не включал.
- **Модели Gemma 4** — на странице Gemma Terms указано, что для них действует Apache-2; сами модели и их размеры не проверял.
- **Замеры латентности на целевом железе** (RTX 5060 Ti, Blackwell sm_120) — не делались и не могли делаться: GPU трогать нельзя. Все цифры скорости — либо из карточек (melsmm: 0.022 с/пример через vLLM), либо отсутствуют.
- **Качество `RUPunct_big`/`kontur` в F1** — публичных метрик нет ни у одной; это и есть причина поставить их в список «мерить самому».
