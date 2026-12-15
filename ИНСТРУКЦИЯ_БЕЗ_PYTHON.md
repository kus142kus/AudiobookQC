# Как установить и использовать AudiobookQC без Python

[← Главная](README.md) · [Официальные выпуски](https://github.com/kus142kus/AudiobookQC/releases)

**Не требуется:** Python, GitHub Desktop, распаковка исходного кода или поиск специальных GitHub Actions Artifacts.

1. Перейди в [GitHub Releases](https://github.com/kus142kus/AudiobookQC/releases).
2. Открой **[стабильный выпуск v2.0.0](https://github.com/kus142kus/AudiobookQC/releases/tag/v2.0.0)** (опубликован 14 декабря 2026 года) и раскрой **Assets**. Все пять платформенных пакетов и их SHA-256 уже доступны.
3. Выбери один установщик для своего процессора:
   - **Windows x64:** AQC-Setup.exe — самостоятельно скачивает и проверяет AQC-Model.zip из того же выпуска.
   - **Mac M1–M5:** AudiobookQC-Mac.dmg — перетащи приложение в «Программы».
   - **Mac Intel:** AudiobookQC-Mac-Intel.dmg — если опубликован.
   - **Ubuntu/Debian x64 / ARM64:** соответствующий AudiobookQC-Linux-x64-Setup.deb или AudiobookQC-Linux-ARM64-Setup.deb.
   - **Другие Linux:** соответствующий -INSTALL.sh с проверкой SHA-256, если опубликован.
4. Windows и Linux при установке/первом запуске требуют интернета и свободного места для моделей. У Mac DMG модели уже внутри.
5. Открой **«Новая проверка»**, выбери аудио и рукопись DOCX/TXT (в одной или разных папках) и нажми **«Начать проверку»**.
6. Word готовой части появляется по окончании анализа части; длинные записи автоматически делятся на **20 минут**. Итоговый Word доступен после всей книги.

**Не путай результат GitHub Actions с публичным релизом.** Не скачивай «Source code» как программу. Не отключай антивирус, SmartScreen или Gatekeeper глобально; если есть сомнения в происхождении файла, не запускай его.

[Подробная инструкция](docs/Установка-в-общем-доступе.md) · [Руководство](docs/Руководство-пользователя.md) · [FAQ](docs/Частые-вопросы.md) · [Помощь](https://github.com/kus142kus/AudiobookQC/issues).
