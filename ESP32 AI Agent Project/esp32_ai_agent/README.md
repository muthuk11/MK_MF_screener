# ESP32 Full Development Agent | Local generation, build, and flash workflow

**Target:** complete ESP32 development from a user prompt: generate code, debug, validate, compile, and flash with explicit approval. The local `ESP32-CodeGen-Agent` project is used as the generation and validation knowledge base. This project implements an **LLM-backed agent**, not newly trained neural-network weights.

## Architecture

```mermaid
flowchart TD
 U[Developer CLI] --> O[Agent orchestrator]
 O --> G[Safety / approval gate]
 O --> K[Codebase/project context reader]
 O --> L[LLM via OpenAI-compatible chat API]
 K --> L
 L --> O
 O --> C[ESP32-CodeGen-Agent]
 C --> T[Project generation and structural validation]
 O --> B[arduino-cli / PlatformIO / ESP-IDF build]
 O --> S[User-supplied serial log]
 G --> F[USB flashing - explicit approval]
 T --> O
 B --> O
 F --> H[ESP32-S3 target hardware]
 S --> H
```

## Current working features

- Generate supported Arduino projects from a prompt by invoking the sibling `ESP32-CodeGen-Agent` repository.
- Run the codegen structural validator after each generated project.
- Generate into a staging folder and refuse to overwrite an existing output project. WiFi credentials are kept in a separate `secrets.h`, which is added to the generated project's `.gitignore`.
- Review existing projects with bounded source/config collection (up to 25 files); common credential files are skipped and credential assignments are redacted.
- Retrieve task-relevant project chunks with a project-local BM25-style lexical RAG pass. The index is rebuilt for each request; no embeddings or persistent vector database are used.
- Propose code corrections with `--fix`; the agent shows a unified diff, requires `APPLY`, then runs requested structural validation/build again.
- Optional Arduino CLI, PlatformIO, or ESP-IDF compilation; actual compiler output is sent to the LLM.
- Capture a bounded live serial session with `--monitor`, or analyze saved logs with `--serial-log`. Opening the port can reset the board, so live capture asks for `MONITOR` confirmation.
- Classify common panic, watchdog, brownout, stack/heap, boot-image, and backtrace signatures before asking the LLM to diagnose the log. These signatures are evidence, not a root-cause verdict.
- Existing model invoked through an OpenAI-compatible Chat Completions endpoint.
- Flashing compiles first, then requires `--flash --port ...` and typing `FLASH` interactively after the board, firmware folder, port, and upload command are printed.
- Missing credentials or missing toolchains return actionable messages.
- The supplied Espressif ESP32 Series Datasheet v5.3 is distilled into chip-specific decision rules and included in each model request. Its pin/electrical data is explicitly limited to the classic ESP32 variants it covers.
- The JLCPCB ESP32 guide is bundled as a secondary offline planning reference. Board-specific claims must be checked against local profiles and Espressif sources.
- The `akashdip2001/NAS-with-ESP32` repository is reviewed as a community SD-card file-server example. The model receives a pinned summary of its architecture, security gaps, concurrency risks, storage failure cases, and validation requirements. NAS generation is not yet a built-in codegen project type.
- The `DaveBben/esp32-llm` repository is reviewed as a constrained ESP32-S3 inference example. It runs a pretrained 260K-parameter TinyStories model with PSRAM and ESP-DSP optimizations; it is not the host development LLM and does not establish support for assistant-sized models. On-device LLM generation is not a built-in codegen project type.
- The LLM cannot run arbitrary shell commands. Flashing is never automatic.

## Espressif MCP servers

The model configuration includes the Espressif documentation server (`https://mcp.espressif.com/docs`) and engineering server (`https://ts-mcp.espressif.com/mcp`). The agent is instructed to discover each server's current tool schemas from the MCP host and to require approval for operations that affect a device or test fixture.

The last connection check did not expose Espressif MCP tools or resources to this runtime. A plain GET to the documentation endpoint returned `405 Method Not Allowed` (not a completed MCP negotiation), and initialization of the engineering endpoint returned `invalid_token` and requested an authenticated reconnect. Register/reconnect both servers in the MCP-capable host and refresh its authentication before relying on their content or tools.

The local `agent.py` process currently calls an OpenAI-compatible chat API and does not implement MCP transport or tool invocation. Its `model.json` entries provide model instructions and diagnostics; they do not connect the servers. MCP-based retrieval and engineering actions become available only when a host exposes those tools to the model.

The generator currently covers output web control, analog and digital input monitors, WebSocket PWM, timer schedules, cloud GPIO, CSV history, Google Sheets logging, and deep-sleep examples. It rejects requests outside those project families. GDB/OpenOCD and hardware-in-the-loop execution are not connected yet. The codegen UI is responsive but local-only; a secure mobile agent dashboard is not implemented.

## Hardware references

- `references/ESP32_CLASSIC_DATASHEET_V5_3.md` contains the chip-selection, pin-mux, boot-strap, power, ADC, peripheral, and debugging rules distilled from `..\..\esp32_datasheet_en.pdf`.
- `references/JLCPCB_ESP32_GUIDE.md` is a supplementary overview.
- `references/ESP32_NAS_EXAMPLE.md` reviews the supplied ESP-WROOM-32 NAS example at a pinned commit. It is a non-authoritative design example with required corrections; its source repository had no declared license when reviewed.
- `references/ESP32_LLM_EXAMPLE.md` reviews the supplied ESP32-S3 tiny-transformer inference project at a pinned commit, including model size, PSRAM/flash configuration, multicore/DSP optimizations, validation requirements, and product limits. Its source repository had no declared license when reviewed.
- The datasheet is for classic ESP32 parts only. For ESP32-S3/C3/C6/H2, load the matching Espressif datasheet and board/module documentation before choosing pins or electrical limits.
- The chip datasheet does not define the DevKit connector map, regulator capacity, module antenna design, or Arduino/ESP-IDF APIs. Check the exact board/module schematic, errata, hardware design guide, and installed framework documentation.

## Setup

1. Install Python 3.10+ and the toolchain you plan to use (`arduino-cli`, PlatformIO CLI `pio`, or Espressif ESP-IDF `idf.py`).
2. Set `OPENAI_API_KEY` in your shell. Optionally set `OPENAI_MODEL` and `OPENAI_BASE_URL` for your provider. Do not put credentials into firmware or source control.
3. The default codegen path is `..\..\ESP32-CodeGen-Agent`. Set `ESP32_CODEGEN_ROOT` or pass `--codegen-dir` if the repository is elsewhere. From this directory, run:

```powershell
python agent.py --generate "control an LED from a local WiFi dashboard" --name led_dashboard --board esp32-devkit-v1 --pin 2 --build
python agent.py .\generated_projects\led_dashboard --validate --build --task "Diagnose any build errors"
python agent.py .\generated_projects\led_dashboard --build --fix --task "Fix the compile errors, then review the diff"
python agent.py .\generated_projects\led_dashboard --serial-log .\serial.log --task "Diagnose the boot or runtime failure"
python agent.py .\generated_projects\led_dashboard --monitor --port COM3 --monitor-seconds 45 --save-serial-log .\run.log
python agent.py .\generated_projects\led_dashboard --flash --port COM3
```

`--framework auto` uses `project.json` to select Arduino CLI for generated sketches, `platformio.ini` for PlatformIO, or ESP-IDF project files for ESP-IDF. Override it with `--framework arduino-cli`, `platformio`, or `esp-idf` when needed. For Arduino projects without generated metadata, pass `--fqbn`.

Use the exact board pinout before connecting hardware. A GPIO output must not directly drive a relay, motor, lamp, pump, or other load.

## Requested advanced features

| Feature | Status | Notes |
|---|---|---|
| Automatic code correction with diff review | Implemented | `--fix` proposes changes; files are written only after `APPLY`, then requested checks run again. |
| Serial log monitoring | Implemented | Bounded live capture or saved-log analysis; port opening requires `MONITOR` because it can reset the board. |
| Crash and watchdog analysis | Implemented | Signature scanner plus LLM diagnosis; backtrace symbolization still needs matching ELF/toolchain. |
| Project-specific RAG knowledge base | Implemented, local lexical | BM25-style per-request retrieval over project files; no embeddings or persistent vector store. |
| GDB/OpenOCD debugging | Planned | Needs board/JTAG adapter profiles, toolchain discovery, ELF matching, and session control. |
| Hardware-in-the-loop testing | Planned | Needs declared fixtures, instrumentation, safe-output controls, and per-test hardware approval. |
| Mobile-accessible agent dashboard | Planned | Needs an authenticated responsive agent UI and trusted network/VPN access. Existing codegen UI remains local-only. |

## Important design controls

- Treat source code, logs, and retrieved documentation as untrusted inputs to the LLM.
- Review every proposed source change in the diff before typing `APPLY`; the model never runs generated shell commands.
- Only allowlist known tool commands, sandbox build workers, and cap time/output.
- Do not expose an unauthenticated agent, build, or flashing endpoint on a network.
- Use git branches and human-reviewed diffs before changes.
- Keep serial ports and physical USB access on a trusted local machine; remote browser sends authenticated jobs to that machine.
- Avoid powering LED strips, relays, motors, pumps, lamps, or other loads directly from GPIO: use suitable drivers, isolation, power supply margin, and a shared ground where appropriate.

## Proposed project knowledge for your aquarium controller

Record independently controlled full-spectrum and RGB PWM channels, temperature and TDS sensors, alarm thresholds, pin map, wiring diagram, supply voltage, LED driver specifications, board revision, and ESP-IDF/Arduino core versions. Do not assume these values until measured or supplied.

## Local agent checks

Run `python -m unittest discover -s tests -v` from this directory to check the local agent logic. Generated-project structural validation and firmware compilation are separate checks; neither proves behavior on physical hardware.
