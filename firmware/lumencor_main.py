"""
LumenCor Main Firmware (ESP32-WROOM-32 + AD8232 + BLE UART + 4-Chamber LEDs).

Acquires single-lead ECG from an AD8232 analog front-end at ~333 Hz, performs
real-time exponential moving average (EMA) baseline subtraction and squared-energy
R-peak detection, drives four PWM LED channels inside a 3D-printed translucent
heart with a physiological 120 ms atrioventricular (AV) conduction delay, streams
samples over Bluetooth Low Energy (Nordic UART Service), and logs batched CSV
recordings to flash memory.
"""

from machine import Pin, PWM, ADC
import gc
import time
import ubluetooth


class BLEUART:
    """Minimal Bluetooth Low Energy Nordic UART Service (NUS) peripheral."""

    def __init__(self, name: str = "ESP32-ECG"):
        self.name = name
        self.ble = ubluetooth.BLE()
        self.ble.active(True)
        self.ble.irq(self.ble_irq)
        self._conn_handle = None
        self._tx_handle = None

        nus_uuid = ubluetooth.UUID("6E400001-B5A3-F393-E0A9-E50E24DCCA9E")
        rx_uuid = ubluetooth.UUID("6E400002-B5A3-F393-E0A9-E50E24DCCA9E")
        tx_uuid = ubluetooth.UUID("6E400003-B5A3-F393-E0A9-E50E24DCCA9E")

        ble_nus = (
            nus_uuid,
            ((tx_uuid, ubluetooth.FLAG_NOTIFY), (rx_uuid, ubluetooth.FLAG_WRITE)),
        )
        ((self._tx_handle, self._rx_handle),) = self.ble.gatts_register_services((ble_nus,))
        self._advertise(self.name)

    def _advertise(self, name: str) -> None:
        name_bytes = bytes(name, "UTF-8")
        adv_data = bytearray(b"\x02\x01\x06") + bytearray((len(name_bytes) + 1, 0x09)) + name_bytes
        self.ble.gap_advertise(100, adv_data)

    def ble_irq(self, event: int, data) -> None:
        if event == 1:  # Central connected
            self._conn_handle, _, _ = data
            print("BLE device connected.")
        elif event == 2:  # Central disconnected
            self._conn_handle = None
            print("BLE device disconnected. Restarting advertising...")
            self._advertise(self.name)

    def send(self, payload: str) -> None:
        if self._conn_handle is not None:
            try:
                self.ble.gatts_notify(self._conn_handle, self._tx_handle, payload)
            except Exception:
                pass


# ----------------------------------------------------------------------
# Hardware Pin Configuration (ESP32-WROOM-32)
# ----------------------------------------------------------------------
ATR_DX_LED_PIN = 16  # Right Atrium LED (PWM)
ATR_SX_LED_PIN = 17  # Left Atrium LED (PWM)
VEN_DX_LED_PIN = 18  # Right Ventricle LED (PWM)
VEN_SX_LED_PIN = 19  # Left Ventricle LED (PWM)
LO_PLUS_PIN = 34     # AD8232 Leads-Off (+) digital indicator
LO_MINUS_PIN = 35    # AD8232 Leads-Off (-) digital indicator
ECG_ADC_PIN = 32     # AD8232 analog output

atr_dx_pwm = PWM(Pin(ATR_DX_LED_PIN), freq=1000, duty=0)
atr_sx_pwm = PWM(Pin(ATR_SX_LED_PIN), freq=1000, duty=0)
ven_dx_pwm = PWM(Pin(VEN_DX_LED_PIN), freq=1000, duty=0)
ven_sx_pwm = PWM(Pin(VEN_SX_LED_PIN), freq=1000, duty=0)

lo_plus = Pin(LO_PLUS_PIN, Pin.IN)
lo_minus = Pin(LO_MINUS_PIN, Pin.IN)

ecg_adc = ADC(Pin(ECG_ADC_PIN))
ecg_adc.atten(ADC.ATTN_11DB)  # Full 0-3.3V ADC dynamic range

# ----------------------------------------------------------------------
# Real-Time Signal Processing & Physiological Timing Constants
# ----------------------------------------------------------------------
SAMPLE_PERIOD_MS = 3        # ~333 Hz sampling rate
REFRACTORY_MS = 400         # Physiological refractory period (prevents double counting)
THRESHOLD_OFFSET = 175000   # Squared-energy threshold for QRS detection
BETA = 0.99                 # EMA baseline tracking coefficient
AV_DELAY_MS = 120           # Atrioventricular conduction delay before ventricular systole
ATRIAL_FADE_MS = 160        # Atrial contraction PWM decay window
VENTRICULAR_FADE_MS = 400   # Ventricular contraction PWM decay window

CSV_FILENAME = "ecg_data_recording.csv"
BATCH_SIZE = 50
data_buffer = []

try:
    with open(CSV_FILENAME, "w") as f:
        f.write("Timestamp,Value,Peak\n")
except Exception:
    pass

atr_active = False
ven_active = False
atr_start = 0
ven_start = 0

running_avg = 0.0
last_peak_ts = 0
peak_count = 0
above_thresh_count = 0

ble = BLEUART("ESP32-ECG")


def trigger_pulse(now_ms: int) -> None:
    """Activate atrial LEDs immediately and schedule ventricular LEDs after AV delay."""
    global atr_active, ven_active, atr_start, ven_start
    atr_active = True
    atr_start = now_ms
    atr_dx_pwm.duty(1023)
    atr_sx_pwm.duty(1023)

    ven_active = True
    ven_start = time.ticks_add(now_ms, AV_DELAY_MS)


def update_leds(now_ms: int) -> None:
    """Update non-blocking PWM duty cycles for smooth atrial & ventricular fade-out."""
    global atr_active, ven_active
    if atr_active:
        elapsed = time.ticks_diff(now_ms, atr_start)
        if elapsed < ATRIAL_FADE_MS:
            duty = max(0, 1023 - int(elapsed * 6.4))
            atr_dx_pwm.duty(duty)
            atr_sx_pwm.duty(duty)
        else:
            atr_dx_pwm.duty(0)
            atr_sx_pwm.duty(0)
            atr_active = False

    if ven_active:
        if time.ticks_diff(now_ms, ven_start) >= 0:
            elapsed = time.ticks_diff(now_ms, ven_start)
            if elapsed < VENTRICULAR_FADE_MS:
                duty = max(0, 1023 - int(elapsed * 2.55))
                ven_dx_pwm.duty(duty)
                ven_sx_pwm.duty(duty)
            else:
                ven_dx_pwm.duty(0)
                ven_sx_pwm.duty(0)
                ven_active = False


def save_buffer() -> None:
    """Flush buffered ECG samples to flash CSV and run garbage collection."""
    global data_buffer
    if not data_buffer:
        return
    try:
        with open(CSV_FILENAME, "a") as f:
            for line in data_buffer:
                f.write(line)
        data_buffer = []
        gc.collect()
    except Exception as exc:
        print("CSV write error:", exc)


# Warm-up baseline stabilization (50 samples)
for _ in range(50):
    val = ecg_adc.read()
    running_avg = (running_avg * 0.9) + (val * 0.1) if running_avg > 0 else val
    time.sleep_ms(SAMPLE_PERIOD_MS)

# Main real-time acquisition & actuation loop
while True:
    ts = time.ticks_ms()
    val = ecg_adc.read()

    # Safety & signal-integrity check via AD8232 Leads-Off pins
    if lo_plus.value() or lo_minus.value():
        ble.send("!\n")
        print("Leads Off detected!")
        atr_dx_pwm.duty(0)
        atr_sx_pwm.duty(0)
        ven_dx_pwm.duty(0)
        ven_sx_pwm.duty(0)
        atr_active = False
        ven_active = False
        time.sleep_ms(100)
        running_avg = ecg_adc.read()
        continue

    # 1. EMA baseline estimation & removal
    running_avg = (running_avg * BETA) + (val * (1.0 - BETA))
    diff = val - running_avg

    # 2. Quadratic energy amplification
    energy = diff * diff

    # 3. Two-sample confirmation to reject single-sample ADC spikes
    if energy > THRESHOLD_OFFSET:
        above_thresh_count += 1
    else:
        above_thresh_count = 0

    is_peak = 0
    if above_thresh_count == 2:
        if time.ticks_diff(ts, last_peak_ts) > REFRACTORY_MS and val > running_avg:
            last_peak_ts = ts
            trigger_pulse(ts)
            peak_count += 1
            is_peak = 1
            print(f"R-peak #{peak_count} | ADC: {val}")

    update_leds(ts)

    data_buffer.append(f"{ts},{val},{is_peak}\n")
    if len(data_buffer) >= BATCH_SIZE:
        save_buffer()

    ble.send(f"{val}\n")
    time.sleep_ms(SAMPLE_PERIOD_MS)
