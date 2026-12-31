# ESP32 breadboard assembly reference

Layout reference: https://www.schematik.io/blog/esp32-on-a-breadboard

Place a development board across the breadboard center gap so opposite header rows remain isolated. Disconnect power while rewiring, establish a common signal ground, and verify breadboard rail continuity because many rails are split. Use 3.3 V logic. Power high-current loads from a suitable external supply and drive them through the required transistor, MOSFET, relay, level shifter, flyback protection, or isolation stage.

Add and test one component at a time. Before power-up, check rail polarity and shorts, confirm each signal against the exact board revision pinout, and account for strapping, UART, USB/JTAG, flash/PSRAM, input-only, ADC, DAC, touch, and RTC restrictions.
