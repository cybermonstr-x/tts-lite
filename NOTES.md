# NOTES.md — TTS Lite (протокол умной памяти сессии)

## Статус: v1.0.5 выпущен (21.09.2026), CI зелёный, 177 тестов OK

## Цели
- Десктопное TTS-приложение (PySide6): Edge TTS, Piper, Supertonic
- Безопасность, CI/CD, GitHub Pages, инсталляторы
- v1.0.5 = первый стабильный публичный релиз

## Сделано (ключевые file:line)
- `audio/export.py:37` — `_concat_with_crossfade` equal-power (cos/sin) + normalize; `np.clip` в `_save_wav`/`_save_mp3`
- `audio/export.py:171` — пустой audio пропускается (фикс Supertonic "zero-size array")
- `audio/playback.py` — crossfade УДАЛЁН из playback (Edge TTS щелчки)
- `tts/piper_wrapper.py:293` — `np.concatenate(audio_chunks)` (внутренние чанки Piper, crossfade НЕ нужен — тесты показали jump ≤0.013)
- `build.spec:26-51` — `collect_all('piper')` + ручной espeak-ng-data + espeakbridge.pyd (фикс краша frozen exe)
- `build.spec:63-67` — hiddenimports piper.phonemize_espeak и др.
- `ui/main_window.py:40` — APP_VERSION = "1.0.5"
- `utils/translations.py`, `tts/engine.py`, `promo.txt`, `README*.md`, `docs/index.html` — "31 язык" → "Russian + English"
- `promo.txt` — дефолтный текст (в `build.spec` бандлится)

## Релизы
- v1.0.5: https://github.com/cybermonstr-x/tts-lite/releases/tag/v1.0.5 (Latest)
- Ассеты: TTS_Lite_Windows.zip, macOS.tar.gz, Linux.tar.gz, setup_TTS_Lite_1.0.5.exe
- CI: .github/workflows/build-release.yml (build on push, release on tag)

## Известные баги / следующие шаги
1. **Piper volume fluctuation** — уровень громкости скачет при экспорте файла (пользователь подтвердил, отложено)
2. `.gitignore` обновлён (Qwen_Chat.txt) — не закоммичен? проверить
3. `?? 1790838519445.jpg` — untracked файл (скриншот?), не коммитить

## Ограничения
- Qwen субагент (LM Studio) ненадёжен — контекст переполняется, таймауты SSE
- pip index `pypi.ngc.nvidia.com` — тормозит установки (TLS timeout)
- VPN пользователя — медленные загрузки/загрузки на GitHub

## Полезные команды
- Тесты: `.\venv\Scripts\python.exe -m pytest tests -q` (177)
- Сборка: `pyinstaller build.spec --noconfirm`
- Логи: `%TEMP%\tts_lite\tts_lite.log`
- Релиз: `gh release create/tag`, CI автоматически собирает
