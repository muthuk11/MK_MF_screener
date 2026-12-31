# Espressif ESP32 Series Datasheet v5.3: engineering rules

**Source file:** `../../esp32_datasheet_en.pdf`  
**Document:** Espressif Systems, *ESP32 Series Datasheet*, Version 5.3 (revision history: 2026.07)  
**Applies to:** the classic ESP32 chip series and the exact part numbers listed in the source. This is a chip datasheet, not a DevKit, module, ESP32-S3, ESP32-C3, ESP32-C6, or ESP32-H2 datasheet.

Use these rules as a decision aid. For exact electrical limits, package wiring, antenna layout, firmware APIs, chip-revision workarounds, and board connector pins, follow the exact module/board documentation, the ESP32 Technical Reference Manual, the SoC errata, the ESP32 Hardware Design Guidelines, and the selected framework's versioned documentation. Datasheet page references below use the printed page numbers, which match the PDF page numbers for cited sections.

## First identify the silicon and board

Do not treat “ESP32” as one pin-compatible chip. Before choosing a GPIO, voltage, memory configuration, feature, or FQBN:

1. Identify the exact board and module marking, then the ESP32 part number and chip revision when available.
2. Check whether the reference applies to classic ESP32. For S2/S3/C2/C3/C5/C6/H2 and other family members, use that chip's own datasheet and errata. Do not transfer this document's GPIO numbers, ADC map, touch support, boot straps, current values, or peripheral limits to another family.
3. Check the board schematic and pinout to find which chip GPIOs are actually exposed, occupied by onboard devices, or connected to USB, flash, PSRAM, LEDs, or the USB-UART bridge.
4. Check the installed Arduino core, ESP-IDF version, and board package before relying on a peripheral API or a datasheet feature.

The v5.3 comparison table identifies ESP32-D0WD-V3, ESP32-U4WDH, and ESP32-D0WDRH2-V3 as current variants in its scope; it marks ESP32-S0WD, ESP32-D0WD, ESP32-D0WDQ6, and ESP32-D0WDQ6-V3 as **NRND**, and ESP32-D0WDR2-V3 as **EOL**. Do not recommend NRND/EOL parts for a new design without an explicit legacy requirement. In-package flash/PSRAM, package size, chip revision, VDD_SDIO voltage, and temperature grade vary by part. Never infer memory size, GPIO availability, or temperature grade from only a board's “ESP32” label. (Datasheet pp. 1, 11, 26.)

## Select GPIOs in this order

For every signal, record the board pin label, chip GPIO, direction, voltage, peripheral function, reset state, and any shared onboard use. Then check the following classic ESP32 constraints:

| GPIO group | Datasheet constraint | Agent decision |
|---|---|---|
| GPIO6–GPIO11 | Connected to the SPI flash interface on common classic ESP32 modules; also used by in-package memory configurations. | Reserve for memory unless the exact chip/module schematic proves otherwise. Do not use as general I/O by default. |
| GPIO34–GPIO39 | Input-only; no output driver and no internal pull-up or pull-down. Some package/module variants may not expose every pad. | Use only as inputs after checking exposure. Add external bias resistors when the circuit needs a defined level. |
| GPIO0, GPIO2, GPIO5, GPIO12/MTDI, GPIO15/MTDO | Strapping pins sampled at reset. External circuitry can change boot mode, VDD_SDIO selection, boot logging, or SDIO timing. | Prefer other pins for external loads and strong pull resistors. If unavoidable, prove reset-time levels against the exact module schematic and boot configuration. |
| GPIO1/U0TXD and GPIO3/U0RXD | Common UART0/programming and boot-log signals. | Preserve access for serial upload and logs unless the board has a documented alternate programming/debug path. |
| GPIO12–GPIO15/MTDI, MTCK, MTMS, MTDO | JTAG signals; several are also straps and ADC2/touch signals. | Keep available when JTAG debugging is required. Do not assign a conflicting peripheral without documenting the tradeoff. |
| GPIO16/GPIO17 | May be used by in-package flash/PSRAM variants or module memory wiring. | Check the exact part/module schematic before assigning. |

The chip samples straps at reset. The latch retains the sampled state; strap pins become ordinary I/O after reset, but their attached circuits still affect boot. GPIO0=1 selects normal SPI boot; GPIO0=0 and GPIO2=0 select download boot. MTDI/GPIO12 selects the VDD_SDIO source/voltage unless eFuse override applies: the default low state selects the VDD3P3_RTC-fed path, while high selects the internal 1.8 V LDO. A wrong level can prevent the selected flash/PSRAM from operating. GPIO15/MTDO controls boot UART printing and, with GPIO5, SDIO timing. eFuse overrides are one-time configuration. (Datasheet pp. 17, 20–25.)

All GPIO outputs are disabled during reset. Firmware pin initialization therefore cannot guarantee a safe load state before application code starts. For a relay, motor, heater, pump, lock, lamp, or other actuator, require an external driver and a hardware-defined safe state; account for reset and brownout intervals. Never connect a load directly to a GPIO.

### Classic ESP32 analog map

This table is only for the classic ESP32 in this datasheet. Board/module exposure and framework restrictions still apply.

| Function | Classic ESP32 pins |
|---|---|
| ADC1 | GPIO36/CH0, GPIO37/CH1, GPIO38/CH2, GPIO39/CH3, GPIO32/CH4, GPIO33/CH5, GPIO34/CH6, GPIO35/CH7 |
| ADC2 | GPIO4/CH0, GPIO0/CH1, GPIO2/CH2, GPIO15/CH3, GPIO13/CH4, GPIO12/CH5, GPIO14/CH6, GPIO27/CH7, GPIO25/CH8, GPIO26/CH9 |
| 8-bit DAC | GPIO25/DAC1 and GPIO26/DAC2 |
| Capacitive touch | GPIO4/T0, GPIO0/T1, GPIO2/T2, GPIO15/T3, GPIO13/T4, GPIO12/T5, GPIO14/T6, GPIO27/T7, GPIO33/T8, GPIO32/T9 |

GPIO34–GPIO39 are input-only even where they provide ADC1. The datasheet reports ADC nonlinearity and default chip-to-chip measurement differences; ADC readings need calibration and application-level validation. At attenuation 3, the stated effective measurement range ends around 2.45 V and accuracy worsens above that. Scale analog inputs so the voltage stays within the exact pin/domain limits and ADC measurement range. Use a calibrated driver/API and consider an external ADC when precision is important. Check current ESP-IDF documentation for ADC2/Wi-Fi coexistence restrictions; do not infer those software restrictions from the pin table alone. The datasheet notes limited application scenarios for the classic touch sensor because it has not passed its stated conducted-susceptibility test. (Datasheet pp. 43–48.)

## Power, I/O, and reset decisions

- Treat absolute maximum ratings as damage boundaries, not operating targets. The datasheet gives 3.6 V as the maximum supply-pin rating and 2.3–3.6 V as the general operating range; variants with in-package 3.3 V flash/PSRAM require a 3.0 V minimum. The typical supply is 3.3 V, with an external source recommendation of at least 500 mA for the chip design. Check the actual module/board regulator, USB input path, peripherals, and transient margin separately. (Datasheet pp. 19, 51.)
- Use 3.3 V logic only unless the exact board/module explicitly provides level shifting. The GPIO input thresholds are specified relative to that pin's I/O supply domain; the chip is not a 5 V-tolerant interface. Do not equate a 3.6 V absolute-maximum supply rating with a valid 3.6 V GPIO signal.
- Do not use a GPIO's maximum drive-strength test numbers as a recommended continuous load current. Output drive varies by pin power domain and aggregate loading. Use transistor/MOSFET drivers, motor drivers, relay modules, or other correctly rated interfaces as needed.
- Budget for radio current. Under the datasheet's stated 3.3 V, 25 °C RF test conditions, typical Wi-Fi transmit current is about 240 mA for 802.11b at +19.5 dBm, 190 mA for 802.11g, and 180 mA for 802.11n; receive is about 95–100 mA. These are mode-specific chip measurements, not a complete-board maximum or a guaranteed peak. Diagnose brownouts by examining the supply path and measuring the actual board under its radio and load conditions. (Datasheet pp. 51–53.)
- The listed chip-only sleep figures include about 0.8 mA for light sleep, 150 µA for deep sleep with ULP active, 10 µA for RTC timer plus RTC memory, 5 µA for hibernation, and 1 µA for power-off. They are not development-board current guarantees. Regulators, USB-UART bridges, LEDs, sensors, pull resistors, and wake circuitry can dominate real sleep current. Measure the assembled product before claiming battery life. (Datasheet p. 30.)
- Do not leave CHIP_PU floating. Allow the supply rails to settle before releasing reset; the datasheet specifies at least 50 µs for rail stabilization and at least 50 µs low for reset. It recommends a supply supervisor for battery use and pulling CHIP_PU low when the supply falls below 2.3 V. For custom boards, follow the hardware design guide's reset and discharge circuits. (Datasheet pp. 17, 19.)
- Match external flash and PSRAM voltage to the selected chip's VDD_SDIO configuration. Do not copy a bare-chip power scheme into a module/DevKit design; follow the exact module schematic and Espressif hardware design guidelines. (Datasheet pp. 18–21, 24.)

## Peripheral capability is not a board pin guarantee

The classic ESP32 provides a GPIO matrix for many functions, but multiplexing creates conflicts. Check the selected board, pin mux, framework support, memory wiring, and every other assigned function before generating code.

- UART: three controllers; UART0 is commonly used for boot messages and serial flashing. UART signals can often be routed through the GPIO matrix, subject to board wiring.
- I2C: two controllers. The datasheet describes 100 kbit/s standard and 400 kbit/s fast modes; it notes higher rates are constrained by SDA pull-up strength. Select the bus rate from the devices, wiring, capacitance, and pull-ups.
- SPI: SPI0/SPI1 are tied to memory functions; general-purpose SPI controllers and default pin sets must be checked against the selected board. Do not reassign flash pins.
- LEDC: the chip lists 16 channels and timer-based PWM. Channel count, frequency/resolution tradeoffs, and API availability depend on the selected ESP32 core version. Validate the actual build.
- MCPWM: use for motor-control waveforms only with an appropriate external power stage, protection, and fault handling. The ESP32 pin is a logic signal, not a motor supply.
- TWAI: the controller implements the protocol but requires a compatible external CAN/TWAI transceiver and correct bus termination. It is not a direct CAN-bus electrical interface. Bit-rate support also varies by chip revision.
- Ethernet: the chip provides a MAC, not a complete physical Ethernet interface; an external PHY and board-level clock/RMII/MII design are required.
- ADC, DAC, touch, RTC wake, SD/SDIO, JTAG, and USB/UART functions have pin, power-domain, or reset constraints. Verify the exact mapping before code generation.

Datasheet peripheral descriptions explain silicon capability, not the exact Arduino or ESP-IDF API. For generated firmware, use the selected framework/core version's documentation and compiler output; do not invent function names, supported pins, or simultaneous-use guarantees.

## Hardware-design and security boundaries

- A chip datasheet does not specify a DevKit connector map, onboard regulator capacity, USB-UART wiring, module antenna implementation, or peripheral breakout. Require the exact board/module schematic and documentation for those details.
- Use Espressif Hardware Design Guidelines and the module reference design for antenna keep-out, matching, decoupling, reset, flash/PSRAM, PCB layout, and RF certification. Datasheet radio power is not permission to exceed local radio regulations or module certification limits.
- eFuse is one-time programmable. Never propose or perform eFuse burns, flash-encryption/security provisioning, or permanent download-mode/JTAG changes as routine debugging. Explain irreversible consequences and require explicit approval before any such action.
- Confirm silicon revision and review ESP32 Series SoC Errata/ECO workarounds before relying on affected peripherals or security features.

## Debug and validation reasoning

| Symptom | First evidence to request/check |
|---|---|
| Board fails to boot after wiring | Exact module/board; strap pin levels at reset; GPIO0/GPIO2 boot state; GPIO12/VDD_SDIO; external pull resistors; CHIP_PU and supply ramp; UART boot log. |
| Brownout/reset during Wi-Fi or actuator start | Actual 3.3 V rail at the board under load; regulator/cable/USB capacity; radio transmit mode; actuator supply and driver; shared-ground/layout. Do not diagnose from firmware alone. |
| ADC readings saturate, drift, or disagree | Exact ADC pin/channel and chip family; input divider and voltage; attenuation; ADC calibration; radio state/ADC2 restrictions; grounding/noise; reference the datasheet's range/error conditions. |
| Peripheral does not appear on a pin | Exact board pinout and SoC; pin mux/GPIO matrix; reserved flash/PSRAM pins; strap/debug/UART conflict; framework/core version; actual compile and serial output. |
| Upload fails or serial logs disappear | Board FQBN and module; UART0 wiring/bridge; port and cable; GPIO0/GPIO2 boot straps; reset/CHIP_PU; whether user firmware repurposed serial pins. |
| Battery life is far below estimate | Measure the complete board in each state; check Wi-Fi association/transmit duty, wake rate, regulator quiescent current, USB bridge, LEDs, sensors, external pulls, and RTC-retained peripherals. |

Do not claim the hardware is validated from compilation or this datasheet alone. Structural checks, framework compilation, pin/schematic review, electrical measurements, and hardware-in-loop behavior are distinct evidence levels.
