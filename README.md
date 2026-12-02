# LumenCor — Real-Time ECG-Driven 3D Cardiac Actuation & BLE Telemetry

> **ESFE 2025 Applied Engineering Project** — Lodz University of Technology (2025–2026)  
> **My Role:** Lead Developer, **Work Package 2** (*Hardware/Software Integration, Embedded DSP & BLE Telemetry*)  
> **Documentation:** [`LumenCor_Pitch_Deck.pdf`](./docs/LumenCor_Pitch_Deck.pdf) · [`LumenCor_Technical_Application_ESFE2025.pdf`](./docs/LumenCor_Technical_Application_ESFE2025.pdf)

---

## Overview

In cardiology education, students usually learn electrocardiograms from static 2D traces, while high-fidelity patient simulators (such as *SimMan ALS* or *HAL S1000*) cost tens of thousands of euros and replay synthetic internal rhythms rather than reacting to a user's own heartbeat.

**LumenCor** was developed as an affordable (~150 PLN BOM) educational prototype combining a **single-lead `AD8232` ECG front-end** and an **`ESP32-WROOM-32`** microcontroller with:
1. A **3D-printed translucent PETG anatomical heart** containing four internal chamber LEDs driven by physiologically timed PWM signals.
2. Live **Bluetooth Low Energy (BLE Nordic UART Service)** telemetry streaming ADC values to a mobile ECG plotter app.
3. On-device **flash CSV logging** and offline **Python verification scripts**.

---

## System Architecture & Signal Flow

```mermaid
flowchart LR
    A["3-Lead Electrodes<br/>(RA, LA, RL)"] --> B["AD8232 Analog Front-End<br/>- Gain & Analog Filtering<br/>- LO+ / LO- Leads-Off Detect"]
    B -->|GPIO 32 ADC @ 333 Hz| C["ESP32-WROOM-32<br/>(MicroPython Firmware)"]
    B -->|GPIO 34, 35| C
    C --> D["Real-Time DSP Engine<br/>- EMA Baseline (beta=0.99)<br/>- Squared Energy (val - EMA)^2<br/>- 2-Sample Confirm + 400 ms Refractory"]
    D -->|GPIO 16, 17 PWM| E["Atrial LEDs (R/L)<br/>160 ms Decay"]
    D -->|"+120 ms AV Delay<br/>GPIO 18, 19 PWM"| F["Ventricular LEDs (R/L)<br/>400 ms Decay"]
    C -->|BLE NUS Notify| G["Mobile ECG Plotter<br/>(Real-Time Trace)"]
    C -->|Batched 50-sample Flush| H["On-Board CSV Logger"]
```

---

## Hardware Pinout (`ESP32-WROOM-32` ↔ `AD8232` ↔ 3D Heart)

| Peripheral / Signal | Direction | ESP32 GPIO | Technical Notes |
|---|---|---|---|
| **AD8232 `OUTPUT`** | Input (Analog) | `GPIO 32` | 12-bit ADC with `ADC.ATTN_11DB` (0–3.3 V range), sampled at ~333 Hz |
| **AD8232 `LO+` (Leads-Off +)** | Input (Digital) | `GPIO 34` | Hardware disconnect check; zeroes PWM outputs and alerts BLE (`!`) |
| **AD8232 `LO-` (Leads-Off -)** | Input (Digital) | `GPIO 35` | Paired electrode contact check |
| **Right Atrium LED (`ATR_DX`)** | Output (PWM) | `GPIO 16` | 1 kHz PWM, triggers on QRS detection (160 ms decay) |
| **Left Atrium LED (`ATR_SX`)** | Output (PWM) | `GPIO 17` | 1 kHz PWM, synchronized atrial excitation |
| **Right Ventricle LED (`VEN_DX`)** | Output (PWM) | `GPIO 18` | 1 kHz PWM, **+120 ms AV conduction delay** (400 ms decay) |
| **Left Ventricle LED (`VEN_SX`)** | Output (PWM) | `GPIO 19` | 1 kHz PWM, **+120 ms AV conduction delay** (400 ms decay) |

---

## Real-Time R-Peak Detection

Because surface ECG recorded with `AD8232` shows baseline drift and motion artifacts, the MicroPython firmware runs a lightweight O(1)-memory detector at 333 Hz:

1. **Exponential Moving Average (EMA) Baseline Removal:**
   $$\text{baseline}_t = \beta \cdot \text{baseline}_{t-1} + (1 - \beta) \cdot x_t \qquad (\beta = 0.99)$$
2. **Squared-Energy Amplification:**
   $$E_t = (x_t - \text{baseline}_t)^2$$
   Squaring suppresses low-amplitude P/T waves and slow baseline drift while emphasizing the steep QRS slope.
3. **Refractory & Confirmation Rules:** Requires **2 consecutive samples** above `THRESHOLD_OFFSET = 175,000`, positive deflection ($x_t > \text{baseline}_t$), and a **400 ms refractory window** before triggering atrial systole (`t = 0 ms`) and delayed ventricular systole (`t + 120 ms`).

![LumenCor ECG Pipeline Reproduction](./figures/lumencor_rpeak_pipeline.png)

---

## Safety & Design Considerations (IEC 60601 Context)

- **Battery Isolation:** Powered strictly from an isolated **5V portable power bank** during human electrode testing (never mains-connected adapters).
- **Leads-Off Monitoring:** Continuous polling of `LO+` / `LO-` pins disables all LED PWM channels and notifies the BLE client if an electrode detaches.
- **Enclosure:** 3D-printed translucent **PETG** shell with routed internal wiring channels separating electronics from skin contact.
- **Scope:** Designed as a non-diagnostic educational physiology demonstrator (TRL 4 lab prototype).

---

## Repository Structure

```text
lumencor-ecg-3d-heart/
├── README.md
├── requirements.txt
├── LICENSE
├── .gitignore
├── firmware/
│   ├── lumencor_main.py               # ESP32 MicroPython firmware (AD8232 + DSP + PWM + BLE + CSV)
│   ├── ble_playback_simulator.py      # 333 Hz BLE UART CSV playback simulator for bench testing
│   └── moving_average_rpeak_bpm.py    # 500 Hz moving-average R-peak & BPM prototype
├── analysis/
│   └── analyze_ecg.py                 # Offline Python DSP verification & 3-panel plotter
├── data/
│   └── sample_recordings/             # Recorded AD8232/ESP32 CSV traces (ecg_data_v5_6.csv, ecg_cr1/2.csv)
├── figures/
│   ├── lumencor_rpeak_pipeline.png    # Reproduced ECG + Squared Energy + PWM actuation plot
│   ├── ecg_cr2_raw_plot.png           # Raw bench recording plot
│   └── ecg_filtered_plot.png          # Filtered ECG plot
└── docs/
    ├── LumenCor_Pitch_Deck.pdf                     # Final presentation deck
    └── LumenCor_Technical_Application_ESFE2025.pdf # ESFE 2025 technical & IPR documentation
```

---

## Quick Start

### 1. Offline Signal Processing Reproduction (Python)
```bash
pip install -r requirements.txt
python analysis/analyze_ecg.py
```

### 2. Deploying to ESP32-WROOM-32 (MicroPython)
1. Flash MicroPython onto the `ESP32-WROOM-32` (via Thonny or `esptool`).
2. Upload [`firmware/lumencor_main.py`](./firmware/lumencor_main.py) as `main.py` on the board.
3. For bench debugging without electrodes, upload [`data/sample_recordings/ecg_data_v5_6.csv`](./data/sample_recordings/ecg_data_v5_6.csv) and [`firmware/ble_playback_simulator.py`](./firmware/ble_playback_simulator.py), then connect with a BLE Nordic UART app (e.g., Adafruit Bluefruit Connect).

---

## Team & Acknowledgments

Developed during the **Entrepreneurial Skills for Engineers (ESFE 2025)** program at **Lodz University of Technology** by:
- **Alessandro Zambon** — *WP2 Lead Developer: Hardware/Software Engineering & Signal Processing*
- **Agata Kraska** — *Team Leader & Safety/Regulatory Compliance (WP1, WP5)*
- **Mateusz Bernacki** — *3D Anatomical CAD & Additive Manufacturing (WP3)*
- **Anna Benfatto** — *Market Analysis & Business Strategy (WP4)*
- **Piotr Grzelak** — *Hardware Integration & Testing*
