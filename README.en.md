# AudiobookQC — offline audiobook proofreading

[Русский](README.md) · [Official downloads](https://github.com/kus142kus/AudiobookQC/releases) · [OS download chooser](https://kus142kus.github.io/AudiobookQC/#downloads) · [Report an issue](https://github.com/kus142kus/AudiobookQC/issues)

**AudiobookQC** is a free local desktop application for Russian-language audiobook narrators and editors. It compares an audio recording with its DOCX/TXT manuscript, flags possible word substitutions, omissions, repeats and some audio defects, and exports time-coded Word reports.

## Download and release status

**A source version labelled 2.0.0 is not proof of a published stable binary release.** Only download a file that appears in the **Assets section of an actual published [GitHub Release](https://github.com/kus142kus/AudiobookQC/releases)**. Until a complete 2.0.0 release exists, older Beta 15 remains a separate prerelease. The OS chooser intentionally disables links for unavailable stable packages. [Build status](https://github.com/kus142kus/AudiobookQC/actions).

| System / architecture | Asset name, if actually published |
| --- | --- |
| Windows 10/11 x64 (Intel/AMD) | AQC-Setup.exe (automatically downloads its matching AQC-Model.zip) |
| macOS Apple Silicon (M1–M5) | AudiobookQC-Mac.dmg |
| macOS Intel | AudiobookQC-Mac-Intel.dmg |
| Ubuntu/Debian Linux x64 | AudiobookQC-Linux-x64-Setup.deb |
| Ubuntu/Debian Linux ARM64 | AudiobookQC-Linux-ARM64-Setup.deb |
| Other supported Linux distributions | AudiobookQC-Linux-x64-INSTALL.sh or AudiobookQC-Linux-ARM64-INSTALL.sh |
| Windows ARM64 | No verified native app; x64 installer emulation smoke test is not a full app compatibility test |

Linux and Intel macOS builds require native CI verification and actual release assets; user-device coverage is still limited. macOS packages may be unsigned or not notarized. Do not disable your operating system's protection to install the application.

## Get started

1. Install the package for your OS and CPU. The Windows installer downloads the model from the **same release** and checks its SHA-256. Linux installation/first run requires internet for the verified large archive. macOS DMGs bundle their models.
2. Open **New check** (Новая проверка). Use **Choose folder with two files** (Выбрать папку с двумя файлами) for a single matching pair, or select audio and manuscript individually from different folders.
3. Click **Start checking** (Начать проверку). Whisper is the primary speech engine and GigaAM rechecks selected discrepancies. Long recordings are processed in **20-minute parts**; the first Word report appears after the first part finishes.
4. Play each flagged segment, mark it **Fixed** (Исправлено) or **Not an error** (Не ошибка), export part reports, then **Download final Word** (Скачать итоговый Word) when the full recording finishes.

Input: DOCX/TXT manuscripts; MP3/WAV/M4A/FLAC audio and other formats subject to codec support. Start with a 5–10-minute sample and its exact manuscript. The app does not edit your audio file.

**Results are candidates, not proven narration errors.** ASR can make mistakes and miss real errors. Claims about stress, acoustic clicks, precision or recall require human validation and independently annotated recordings. No universal detection accuracy is claimed.

## Documentation and security

[Russian installation guide](docs/Установка-в-общем-доступе.md) · [Russian user guide](docs/Руководство-пользователя.md) · [FAQ](docs/Частые-вопросы.md) · [Platform limitations](docs/Дополнительные-платформы.md) · [Release process](docs/Публикация.md).

Processing stays on your computer once models have been installed; no cloud transcription service or API key is required. Do not post private recordings, manuscripts or complete reports to public issues. Source is under [MIT](LICENSE); bundled models and third-party libraries have separate terms: [notices](THIRD_PARTY_NOTICES.md).

Developers: source in src/audiobook_qc/, GUI in web/, tests in tests/, CI in .github/workflows/. All published OS packages must be built and verified from the same commit. See [changelog](CHANGELOG.md).
