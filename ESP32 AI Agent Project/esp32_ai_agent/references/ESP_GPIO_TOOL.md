# Espressif GPIO Tool reference

Source: https://github.com/espressif/esp-gpio-tool  
Reviewed commit: `55f12112a8096a0bd063f6777d9ad3fc77521c42`

Use this manufacturer-maintained project as a pin-assignment planning and validation reference for ESP32-family peripherals including ADC, DAC, UART, I2C, I2S, SPI, LEDC, RTC, and touch. Prefer its target-specific capability definitions over generic ESP32 pin charts.

The tool is not the final hardware authority. Confirm assignments against the exact chip datasheet, errata, module documentation, development-board header table, and schematic. Board routing, flash/PSRAM, USB/JTAG, strapping, and onboard devices can make a silicon-capable GPIO unavailable or unsafe.

The repository also describes an experimental GPIO MCP server. Discover its live MCP tools and schemas before use; do not invent calls. Treat assignment results as design evidence, not proof that a physical circuit is electrically correct.

