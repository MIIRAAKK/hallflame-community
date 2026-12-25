# Hallflame Community

**Hands-free voice and screen assistant for Windows 11.** Community adaptation of [Hallflame by Roy](https://github.com/royprateek88-hash/hallflame) (v0.2.0), with a redesigned control centre, Russian-language guidance and an experimental ChatGPT planner. Not affiliated with OpenAI, Google, Spotify or Blender.

[Русский](#русский) · [Install](#install) · [Privacy and limits](#privacy-and-limits) · [Voluntary support](#voluntary-support--добровольная-поддержка)

## What it does

- A small floating flame stays available while you work; start a listening session once, then speak naturally.
- Screen-aware guidance: highlights visible controls and speaks the same next step. Say “next” or “далее” to continue.
- Voice and text commands; Windows application discovery, left/right clicks and keyboard control.
- Local teaching memory: explicitly save workflows and optionally screen references; review them from the control centre.
- White-and-fire-orange interface with separate controls and settings.
- Gemini Live voice (Puck); optional eligible Sign in with ChatGPT account for complex planning, and configurable Gemini quota fallback.
- Tested use cases include navigating Blender menus and locating Spotify tracks. Accuracy depends on the active application, accessibility, network and model.

## Install

Source preview for Windows 11 x64. You need Python 3.14 x64, Node.js 24 LTS (with npm), a Gemini API key, and an eligible ChatGPT plan if using the experimental ChatGPT planner. Providers' availability, fees and usage limits apply. No bundled account or unlimited quota.

1. Clone or download this repository.
2. Open PowerShell in its root and run `powershell -NoProfile -File .\setup.ps1`. The script installs dependencies into a local virtual environment and builds the bridge; it does not start listening.
3. Run `.\.beta\venv\Scripts\pythonw.exe .\bridge\control-center.py`.
4. Enter your own Gemini key through **Ключ Gemini**, connect ChatGPT through its official sign-in flow, select your eligible model and press **Запустить**. Say a command in Russian or English.
5. Press **Остановить** to end the session; turn off the microphone for privacy.

The upstream provider mode can also be started with `.\.beta\venv\Scripts\python.exe -m hallflame` after setup (configure your own provider keys). The optional Dynamic Island link requires a separately installed compatible Island UI and local pairing; the public source does not bundle it or any pairing secret.

## Privacy and limits

Screen/audio may be sent to the configured cloud providers while a session is active. The app is not fully local and does not guarantee every desktop action. Stop or mute it before opening sensitive material. Saved workflows and optional screenshots are stored locally. ChatGPT account credentials are held by the local bridge and protected by Windows DPAPI; the bridge binds to loopback. Gemini credentials are saved in the local per-user configuration. Do not share your configuration, credentials or logs. Review consequential actions before approval. Not intended for safety-critical tasks or competitive game automation. This is a source preview; setup has not yet been verified on an unrelated clean PC.

## License and credits

The original Hallflame and its Python modifications retain the MIT license at `hallflame-src/LICENSE`. The modified Sign-in with ChatGPT DevKit in `bridge/src` is subject to the separate **noncommercial** license in `bridge/LICENSE`; preserve its notices. See `bridge/THIRD_PARTY_NOTICES.md` and the CMU pronunciation dictionary license. This repository is a personal, noncommercial community project, not the upstream official release.

## Русский

Hallflame Community — голосовой помощник для Windows, который видит экран, объясняет следующие шаги и выполняет пользовательские команды. Поддерживает русский язык, плавающий огонёк, постоянное прослушивание после запуска, подсказки на экране, память действий, запуск приложений и текстовые команды.

Для установки нужны Python 3.14, Node.js 24, собственный ключ Gemini и подходящий аккаунт ChatGPT (для режима ChatGPT). Запусти `setup.ps1`, затем `.\.beta\venv\Scripts\pythonw.exe .\bridge\control-center.py`. Введи ключ и войди через официальный экран авторизации. На главной вкладке можно запустить и остановить помощника; модель, голос и аккаунт находятся в настройках.

Проект предназначен для личного некоммерческого использования. Лимиты моделей не обходятся. Экран и звук могут передаваться выбранным провайдерам; выключай помощника при работе с чувствительными данными.

## Voluntary support / Добровольная поддержка

Hallflame Community is free for personal noncommercial use. If you enjoy the project, a star or feedback is already helpful. You may also leave an optional tip for the maintainer's personal work; it does not buy access, features, services, or priority.

**USDT only — Ethereum mainnet (ERC-20)**

```
0xd5b6ec65aa49fd280d5c6d0e3594d5be86049808
```

Check the exact token, network, recipient's deposit requirements and network fee before sending. Blockchain transfers are generally irreversible. Never send via a different network to this address.

Проект бесплатный. При желании можно поддержать автора добровольным донатом в **USDT по сети Ethereum (ERC-20)** на указанный выше адрес. Это не оплата доступа, функций или услуг. Проверьте сеть, комиссию и требования к минимальной сумме пополнения.

## Contributing

Issues and reproducible reports are welcome. Never publish API keys, screenshots containing personal information, or logs with credentials. Include OS version, provider, steps to reproduce and expected behavior.
