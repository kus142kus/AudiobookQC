# Проверка установщиков AudiobookQC 2.0.0

[← Главная](README.md) · [Автоматическая публикация](docs/Публикация.md)

Этот документ для разработчика. **Пользователю Python и GitHub Actions не нужны.**

## Как собирать и проверять

1. Убедись, что код в актуальной ветке main, а scripts/build_installer.py содержит правильный RELEASE_TAG. Не загружай старые Source ZIP, не запускай удалённый workflow «1.0 RC» и не выставляй publish_beta.
2. Запусти тесты: python -m unittest discover -s tests -v и python scripts/preflight_source.py. На Windows и Mac зависимости могут потребовать подготовленного окружения; смотри CI.
3. Проверяй [сборку Windows x64 и Apple Silicon](https://github.com/kus142kus/AudiobookQC/actions/workflows/build.yml) и [другие платформы](https://github.com/kus142kus/AudiobookQC/actions/workflows/platform-matrix-preview.yml).
4. [Единый издатель релиза](https://github.com/kus142kus/AudiobookQC/actions/workflows/publish-all-platforms.yml) должен подтвердить пакеты из одного SHA и все SHA-256 до того, как v2.0.0 станет публичным.
5. Публичный [GitHub Release](https://github.com/kus142kus/AudiobookQC/releases) должен содержать EXE+модель, два DMG и набор Linux x64/ARM64 (.deb, .sh, части архивов и .sha256).
6. Проверь именно **скачанный публичный установщик** на чистом устройстве. После установки проведи 5–10 минут реального распознавания, сравни с DOCX, воспроизведи замечание, поставь паузу и сохрани Word. Затем проверь длинную запись.

## Особенности Windows

Установщик AQC-Setup.exe скачивает AQC-Model.zip **из своего выпуска** и сверяет SHA-256; модель нельзя вручную заменить ZIP от старой Beta. Устанавливать Inno Setup или Python на пользовательский ПК не нужно.

## Особенности Mac

Apple Silicon и Intel требуют разных DMG. Готовность подтверждается не только CI, но и фактическим запуском и экспортом Word; отсутствие Developer ID и нотариализации может вызвать системные предупреждения. Не отключай Gatekeeper глобально.

## Особенности Linux

Проверяй точную архитектуру .deb, системные зависимости, первое скачивание пакета и реальное воспроизведение аудио. Shell-установщик проверяет SHA-256 и сохраняет приложение в ~/.local/opt/AudiobookQC, но самостоятельно не создаёт ярлык в меню.

**Красный CI не означает готовность.** Не объявляй релиз завершённым и не удаляй старые выпуски, пока полный проверенный v2.0.0 не появился в Releases. Подробнее: [план испытаний](docs/План-проверки-точности.md) и [лицензии](THIRD_PARTY_NOTICES.md).
