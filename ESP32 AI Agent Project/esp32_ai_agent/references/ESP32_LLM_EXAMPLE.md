# On-device tiny LLM inference on ESP32-S3

Source: <https://github.com/DaveBben/esp32-llm>

Reviewed commit: `934dab4d242d259abd88678488ea3b62d4fca601` on the `main` branch. The repository had no declared license when reviewed.

## What the example demonstrates

This community project runs inference for a 260K-parameter TinyLlamas/TinyStories checkpoint on an ESP32-S3FH4R2 using ESP-IDF and a modified `llama2.c` implementation. It is evidence that a very small, task-limited transformer can execute locally on a suitable ESP32-S3. It is not evidence that a general-purpose assistant-sized LLM can run on an arbitrary ESP32.

The reviewed configuration targets `esp32s3`, a 240 MHz CPU, 80 MHz quad PSRAM, a 4 MB flash device, performance compiler optimization, and a custom partition table. The selected chip has 2 MB embedded PSRAM. The project reports approximately 1 MB of runtime RAM demand and 19.13 generated tokens per second; that performance claim comes from the repository and was not reproduced in this workspace.

## Model and execution path

- `data/stories260K.bin` is a 1,056,540-byte float checkpoint derived from the TinyLlamas `stories260K` model.
- `data/tok512.bin` is a 6,227-byte tokenizer file.
- ESP-IDF builds both files into a 2 MB SPIFFS `data` partition and flashes that image with the application.
- At boot, firmware mounts SPIFFS, reads the complete checkpoint into allocated memory, maps weight pointers into that buffer, allocates activation buffers and the key/value cache, loads the tokenizer, and generates up to 256 steps.
- The example starts with an empty prompt and prints generated text to the console. It displays loading state and measured throughput on an SSD1306 OLED.
- It divides matrix multiplication and attention work between both ESP32-S3 cores using FreeRTOS tasks, semaphores, and event groups.
- It uses ESP-DSP's ESP32-S3 optimized float dot-product routine and places the component's code/data in RAM through the linker fragment for speed.

## Hardware and software assumptions

- Exact target: ESP32-S3 with enough usable PSRAM; the example names ESP32-S3FH4R2 with 2 MB embedded PSRAM.
- ESP-IDF project, not Arduino firmware.
- ESP-DSP plus third-party u8g2 and ESP-IDF u8g2 HAL components.
- Dual-core execution. A unicore build or another ESP32 architecture requires redesign and benchmarking.
- SSD1306 OLED on project-specific GPIO8/GPIO9 and the configured I2C address. Confirm these pins and the display address against the actual board.
- Custom 4 MB flash partitioning: 1 MB factory application and 2 MB SPIFFS data partition.

## Required reasoning before adapting it

1. Distinguish inference from training. This firmware executes pretrained weights; it does not fine-tune, train, or update the model on the ESP32.
2. Calculate memory from the actual model configuration: checkpoint, tokenizer, activations, two KV caches, attention/logit buffers, task stacks, filesystem, display stack, and internal-memory reserves. File size alone is not the RAM requirement.
3. Check contiguous allocation capacity and whether each allocation lands in internal RAM or PSRAM. Log the minimum free heap and largest free block before and after loading, not only total free heap.
4. Reject incompatible targets early. Classic ESP32 and ESP32-C/H variants do not inherit the S3 SIMD/DSP path, dual-core behavior, embedded PSRAM, pin map, or performance.
5. Pin the ESP-IDF, ESP-DSP, compiler, component, model, tokenizer, and checkpoint-format versions. The manifest's broad dependency ranges are insufficient for reproducible production builds.
6. Validate all filesystem and allocation failures before continuing. The example logs SPIFFS initialization failure but its caller continues toward model loading.
7. Replace process-style `exit()` failure handling with an embedded-safe error state, recovery path, watchdog-aware restart policy, and visible diagnostics.
8. Validate checkpoint headers, dimensions, arithmetic overflow, expected file length, tokenizer compatibility, and integrity hash before mapping pointers or allocating buffers. Treat externally replaceable model files as untrusted binary input.
9. Bound sequence length and prompt length. KV-cache memory grows with layers, sequence length, and KV dimension; generation time and energy grow per token.
10. Benchmark first-token latency, sustained tokens/s, PSRAM bandwidth, heap fragmentation, stack high-water marks, temperature, supply stability, and watchdog behavior using the exact production board.
11. Decide where output goes. A local web/API/chat interface adds Wi-Fi, TLS, request parsing, concurrency, and more memory pressure that this example does not implement.
12. Confirm the licenses and redistribution terms of the repository, model checkpoint, tokenizer, llama2.c-derived implementation, and all components before copying source or shipping binaries. The reviewed repository itself declares no license.

## Validation plan for a derived implementation

- Build with a pinned ESP-IDF release for the exact ESP32-S3 target and inspect the application/partition sizes.
- Verify PSRAM detection, speed, integrity test, allocation capabilities, largest free blocks, and internal-memory reserve at boot.
- Hash the flashed checkpoint/tokenizer and reject truncated, mismatched, or malformed files.
- Test missing SPIFFS, failed mount, missing model, corrupted header, allocation failure, unsupported dimensions, and display absence.
- Compare deterministic greedy output against a host-side reference implementation using the same checkpoint and prompt.
- Measure output correctness before applying multicore or ESP-DSP optimizations; race-test task synchronization over repeated generations.
- Run long generations and repeated restarts while monitoring watchdog resets, heap loss, stack use, temperature, current draw, and output drift.
- Record tokens/s with model identity, sequence position, sampling settings, compiler flags, CPU/PSRAM clocks, and board revision.

## Product boundary

Use this pattern for experiments, constrained offline text generation, and research into small transformer inference. A 260K-parameter TinyStories model has a tiny vocabulary/domain and should not be presented as a capable coding assistant, factual ESP32 expert, or replacement for the host-side development model. For an ESP32 product that needs natural-language behavior, compare a tiny local classifier/intent model, deterministic command grammar, and a remote authenticated LLM service against the memory, latency, privacy, reliability, and connectivity requirements.
