<img src="hallflame-src/assets/hallflame.png" alt="Hallflame flame icon" width="72" align="left">

# Hallflame Community

**Hands-free AI voice and screen assistant for Windows.** Speak naturally, get context-aware on-screen guidance, and automate routine desktop actions without repeatedly pressing a microphone button.

Community adaptation of [Hallflame by Roy](https://github.com/royprateek88-hash/hallflame) (v0.2.0). Free personal noncommercial project, not affiliated with OpenAI, Google, Spotify or Blender.

[Download / Скачать](#download) · [Screenshots](#screenshots) · [Русский](#русский) · [Privacy](#privacy-and-safety) · [Support](#voluntary-support--добровольная-поддержка)

[![Windows 11 x64](https://img.shields.io/badge/Windows%2011-x64-B94316?logo=windows)](https://github.com/MIIRAAKK/hallflame-community/releases)
[![Source preview](https://img.shields.io/badge/release-Windows%20preview-F2E3D8)](https://github.com/MIIRAAKK/hallflame-community/releases)
[![GitHub stars](https://img.shields.io/github/stars/MIIRAAKK/hallflame-community?style=flat)](https://github.com/MIIRAAKK/hallflame-community/stargazers)

## Download

**Windows 11 x64 — [releases](https://github.com/MIIRAAKK/hallflame-community/releases/tag/v0.2.0-community.1).** The project is free to download. Cloud model providers have their own account requirements, fees and quotas.

**[Download Hallflame for Windows — English (61 MiB)](https://github.com/MIIRAAKK/hallflame-community/releases/download/v0.2.0-community.1/Hallflame-Community-Windows-x64-EN.zip)**

1. Extract the entire ZIP into a folder.
2. Double-click `Hallflame.exe`. Python and Node.js are included; the first launch installs public dependencies from PyPI/npm and requires internet.
3. Set up your own Gemini key and eligible ChatGPT sign-in in Settings.

SHA-256: `86f33f2118dd30cacf4b6375169846dec634dd7666dd98a4ac84a6539aa35ba`. The earlier Russian archive passed Kaspersky scanning (5,188 objects, zero detections); the English build uses unchanged runtime executables, and portable GUI/bridge checks passed; a clean remote PyPI download timed out on the test connection. Retry the first setup if needed. The launcher is unsigned, and this is a preview. Do not bypass security warnings.

**Русский:** скачай Windows ZIP, распакуй всё содержимое и запусти Hallflame.exe. При первом запуске нужен интернет, вручную Python и Node.js устанавливать не надо.

The release also contains source code and the [earlier Russian-interface Windows build](https://github.com/MIIRAAKK/hallflame-community/releases/download/v0.2.0-community.1/Hallflame-Community-Windows-x64.zip). The public control centre, memory window and default guidance are in English. Russian voice commands remain supported.

## Meet Hallflame

Hallflame is designed for moments when switching between a chat window and an application interrupts your work. The small floating flame stays available while you work. Start a session once, then speak naturally: the assistant can observe the current screen, identify controls and guide you through the next step.

Use it when learning an unfamiliar program, navigating menus, finding an application by name, or organizing a routine into reusable instructions.

### Screen-aware voice guidance

- **Hands-free conversations:** persistent listening during an active session, with mute and stop controls.
- **Visual guidance:** highlight a visible interface element, explain what to do, and move to the next step when you say “next” or «далее».
- **Desktop interaction:** discover installed Windows applications, click, right-click, type text, and use keyboard commands through the application's executor.
- **Voice and text:** English and Russian commands, with original application labels preserved when appropriate.
- **Local memory:** save instructions or completed workflows on request; optional screen references can be saved explicitly and reviewed separately.
- **Model selection:** Gemini Live with Puck for voice; experimental eligible Sign in with ChatGPT for complex planning, plus a configurable Gemini reserve when ChatGPT quota is exhausted.
- **Control centre:** light fire-orange theme, separate management and settings tabs, and direct access to memory.

## Screenshots

These are genuine Hallflame UI renders from an empty test profile (no personal account, history or API keys).

| Control centre | Settings |
| --- | --- |
| ![Hallflame voice and text control centre](docs/screenshots/control-center.png) | ![Hallflame account and Gemini settings](docs/screenshots/settings.png) |

### Local memory

![Hallflame memory window in a fresh profile](docs/screenshots/memory.png)

The memory view shows saved workflows, instructions, and optional screenshots once you have saved them. You decide what to remember; the demo profile is intentionally empty.

## Try asking

| Goal | Example command |
| --- | --- |
| Launch an installed application | “Open Blender” |
| Find a menu | “Show me where Preferences is in Blender” |
| Continue a guided task | “Next” |
| Inspect the current screen | “Look at my screen” |
| Find a track in Spotify | “Find a song by title and artist” |
| Teach a workflow | “Remember morning setup: open Notepad” |
| Save an explicit screen reference | “Remember screen” |
| Reuse a saved workflow | “Run morning setup” |

Real use cases tested during development include navigating Blender menus and locating Spotify tracks. Accuracy depends on model choice, microphone quality, network latency, application accessibility, and the task. This is a preview, not a promise of perfect automation.

## How it works

```text
Voice / text command
          |
    Gemini Live voice  <----  current screen feed
          |
     Task planner
          |
   visible controls / OCR / Windows UI
          |
   guidance + bounded desktop actions
          |
   explicit local workflow memory
```

The optional ChatGPT planner uses the official local Sign in with ChatGPT integration for eligible plans. The bridge binds to loopback; a short-lived secret is passed directly to the child process. The system can switch to Gemini reserve if the user enabled it and ChatGPT quota is exhausted, without intentionally replaying completed actions.

## Installation from source

Requirements: Windows 11 x64, Python 3.14 x64, Node.js 24 LTS (with npm), a Gemini API key, and an eligible ChatGPT plan for the experimental ChatGPT planner.

1. Clone or download the repository.
2. Open PowerShell in its root and run `powershell -NoProfile -File .\setup.ps1`. The script installs dependencies into a local virtual environment and builds the bridge; it does not start listening.
3. Run `.\.beta\venv\Scripts\pythonw.exe .\bridge\control-center.py`.
4. Enter your own Gemini key through **Gemini API key**, connect ChatGPT through its official sign-in flow, select your eligible model and press **Start**.
5. Press **Stop** to end the session; turn off or mute the microphone when you prefer privacy.

The upstream provider mode can also be started with `.\.beta\venv\Scripts\python.exe -m hallflame` after setup (configure your own provider keys). The optional Dynamic Island link requires a separately installed compatible Island UI and local pairing; no pairing secret or Island installation is included.

## Privacy and safety

- Screen and audio data can be sent to selected cloud providers during an active session. Hallflame is not fully local.
- Stop or mute Hallflame before using sensitive information or opening a confidential window. Review consequential actions and keep the normal security approval safeguards enabled.
- Saved workflows and optional screenshots are stored locally; they are not included in the repository.
- ChatGPT account credentials are held by the local bridge and protected by Windows DPAPI. Gemini credentials are saved in the local per-user configuration.
- Never share your configuration files, keys, passwords, logs, or personal screenshots.
- Model accounts and provider terms apply. No bundled account, unlimited quota, or quota bypass.
- Do not use the project for safety-critical tasks or competitive game automation. Keep antivirus protection enabled.

## Development and testing

The first source preview passed **181 local Python tests** and **3 bridge test suites**; 19 desktop/live tests were excluded from the automated run. Some real Windows UI and voice flows were also checked during development. Fresh installation on every supported configuration and all installed applications cannot be guaranteed.

The project includes the Python application, TypeScript local bridge, tests, installation instructions and upstream license notices. Community feedback, reproducible issues and contributions are welcome.

## Русский

Hallflame Community — голосовой помощник для Windows, который видит экран, может объяснить, куда нажать, и выполнить некоторые команды за тебя. Небольшой огонёк не мешает работать в Blender, браузере и других приложениях.

**Что отличает эту сборку:**

- привычный огонёк и постоянное прослушивание после запуска;
- русские голосовые подсказки, выделение нужных элементов на экране;
- текстовое управление и запуск установленных программ;
- память успешно выполненных действий с отдельным окном просмотра;
- бело-огненный центр управления;
- экспериментальный вход через ChatGPT для сложных действий и Gemini Live для голоса;
- резервный Gemini-режим при исчерпании лимита, если пользователь его включил.

Для загрузки открой [Releases](https://github.com/MIIRAAKK/hallflame-community/releases/tag/v0.2.0-community.1). Инструкции также доступны выше. Для облачных моделей необходимы собственные ключи/аккаунты. Проект не является официальным приложением OpenAI или Google.

## License and credits

The original Hallflame and its Python modifications retain the MIT license at `hallflame-src/LICENSE`. The modified Sign-in with ChatGPT DevKit in `bridge/src` is subject to the separate **noncommercial** license in `bridge/LICENSE`; preserve its notices. See `bridge/THIRD_PARTY_NOTICES.md` and the CMU pronunciation dictionary license. This repository is a personal, noncommercial community project, not the upstream official release.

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

[Report an issue](https://github.com/MIIRAAKK/hallflame-community/issues) · [Browse releases](https://github.com/MIIRAAKK/hallflame-community/releases)
