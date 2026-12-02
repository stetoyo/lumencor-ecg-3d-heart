"""
Alternative Circular-Window Moving-Average R-Peak & BPM Detector (MicroPython).

Early prototype operating at 500 Hz using a 20-sample circular moving average,
dynamic offset thresholding, instantaneous RR-interval BPM estimation, and
4-channel PWM heart LED actuation.
"""

from machine import Pin, PWM, ADC
import time


# Pin Configuration
ATR_DX_LED = 26
ATR_SX_LED = 18
VEN_DX_LED = 32
VEN_SX_LED = 17
LO_PLUS = 4
LO_MINUS = 35
ADC_PIN = 34

atr_dx_pwm = PWM(Pin(ATR_DX_LED), freq=1000, duty=0)
atr_sx_pwm = PWM(Pin(ATR_SX_LED), freq=1000, duty=0)
ven_dx_pwm = PWM(Pin(VEN_DX_LED), freq=1000, duty=0)
ven_sx_pwm = PWM(Pin(VEN_SX_LED), freq=1000, duty=0)
lo_plus = Pin(LO_PLUS, Pin.IN)
lo_minus = Pin(LO_MINUS, Pin.IN)
ecg_adc = ADC(Pin(ADC_PIN))

# DSP & Recording Parameters
WINDOW_SIZE = 20
REFRACTORY_MS = 300
THRESHOLD_OFFSET = 200
CSV_FILENAME = "ecg_data_bpm.csv"
BATCH_SIZE = 50
data_buffer = []

with open(CSV_FILENAME, "w") as f:
    f.write("Timestamp_ms,ADC_Value,Is_Peak\n")

readings = [0] * WINDOW_SIZE
read_index = 0
total_sum = 0
average = 0

atr_active = False
ven_active = False
atr_start = 0
ven_start = 0

last_peak_ts = -REFRACTORY_MS
current_peak_max = 0
current_peak_ts = 0
is_above_threshold = False
peak_count = 0


def trigger_pulse() -> None:
    """Trigger atrial contraction immediately and ventricular contraction +120 ms later."""
    global atr_active, ven_active, atr_start, ven_start
    atr_active = True
    atr_start = time.ticks_ms()
    atr_dx_pwm.duty(400)
    atr_sx_pwm.duty(400)

    ven_active = True
    ven_start = time.ticks_add(atr_start, 120)
    ven_dx_pwm.duty(1023)
    ven_sx_pwm.duty(1023)


def update_leds() -> None:
    """Decay atrial (160 ms) and ventricular (400 ms) PWM brightness."""
    global atr_active, ven_active
    now = time.ticks_ms()

    if atr_active:
        elapsed = time.ticks_diff(now, atr_start)
        duty = min(max(400 - int(elapsed / 16) * 40, 0), 1023)
        atr_dx_pwm.duty(duty)
        atr_sx_pwm.duty(duty)
        if duty <= 0 or elapsed >= 160:
            atr_active = False

    if ven_active:
        elapsed = time.ticks_diff(now, ven_start)
        duty = min(max(1023 - int(elapsed / 40) * 102, 0), 1023)
        ven_dx_pwm.duty(duty)
        ven_sx_pwm.duty(duty)
        if duty <= 0 or elapsed >= 400:
            ven_active = False


def rpeak_detector(val: int, ts_ms: int):
    """Detect local QRS peaks above moving-average + offset and compute BPM."""
    global readings, read_index, total_sum, average
    global last_peak_ts, current_peak_max, current_peak_ts, is_above_threshold, peak_count

    total_sum -= readings[read_index]
    readings[read_index] = val
    total_sum += val
    read_index = (read_index + 1) % WINDOW_SIZE

    average = val if peak_count < WINDOW_SIZE else total_sum // WINDOW_SIZE
    dynamic_threshold = average + THRESHOLD_OFFSET

    if (ts_ms - last_peak_ts) > REFRACTORY_MS:
        if val > dynamic_threshold:
            if not is_above_threshold:
                is_above_threshold = True
                current_peak_max = val
                current_peak_ts = ts_ms
            elif val > current_peak_max:
                current_peak_max = val
                current_peak_ts = ts_ms
        elif is_above_threshold:
            peak_count += 1
            bpm = None
            if last_peak_ts > 0:
                rr_interval = current_peak_ts - last_peak_ts
                if rr_interval > 0:
                    bpm = 60000 // rr_interval
            last_peak_ts = current_peak_ts
            is_above_threshold = False
            return True, current_peak_ts, current_peak_max, bpm
    else:
        is_above_threshold = False

    return False, None, None, None


def save_buffer_to_file() -> None:
    global data_buffer
    if not data_buffer:
        return
    try:
        with open(CSV_FILENAME, "a") as f:
            for line in data_buffer:
                f.write(line)
        data_buffer = []
    except Exception as exc:
        print("File write error:", exc)


while True:
    ts = time.ticks_ms()
    if lo_plus.value() == 1 or lo_minus.value() == 1:
        print("Disconnected electrode")
        time.sleep_ms(200)
        continue

    val = ecg_adc.read()
    is_peak, peak_ts, peak_val, bpm = rpeak_detector(val, ts)
    peak_detected = 1 if is_peak else 0

    if is_peak:
        trigger_pulse()
        bpm_str = bpm if bpm else "---"
        print(f"#{peak_count} | Time: {peak_ts} ms | Val: {peak_val} | BPM: {bpm_str}")

    data_buffer.append(f"{ts},{val},{peak_detected}\n")
    if len(data_buffer) >= BATCH_SIZE:
        save_buffer_to_file()

    update_leds()
    time.sleep_ms(2)
