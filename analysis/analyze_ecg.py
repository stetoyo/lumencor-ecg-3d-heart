"""
Offline Reproduction & Diagnostic Analysis of the LumenCor ECG Pipeline.

Loads a real AD8232/ESP32 CSV recording (`data/sample_recordings/ecg_data_v5_6.csv`),
reproduces the exact MicroPython EMA baseline subtraction + squared-energy
R-peak detector, computes heart-rate (BPM) statistics, simulates the 4-chamber
PWM LED envelopes (120 ms AV delay), and exports `figures/lumencor_rpeak_pipeline.png`.
"""

from pathlib import Path
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt


ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_CSV = ROOT_DIR / "data" / "sample_recordings" / "ecg_data_v5_6.csv"
OUT_FIG = ROOT_DIR / "figures" / "lumencor_rpeak_pipeline.png"

BETA = 0.99
THRESHOLD_OFFSET = 175_000.0
REFRACTORY_MS = 400
AV_DELAY_MS = 120
ATRIAL_FADE_MS = 160
VENTRICULAR_FADE_MS = 400


def run_lumencor_dsp(df: pd.DataFrame) -> tuple[pd.DataFrame, list[int]]:
    """Replay the firmware EMA + squared-energy R-peak detector on recorded samples."""
    ts = df["Timestamp"].to_numpy(dtype=np.int64)
    vals = df["Value"].to_numpy(dtype=np.float64)

    running_avg = float(vals[:50].mean()) if len(vals) >= 50 else float(vals[0])
    ema_trace = np.zeros_like(vals)
    energy_trace = np.zeros_like(vals)
    detected_peaks: list[int] = []

    above_count = 0
    last_peak_ts = -REFRACTORY_MS

    for idx, (t, v) in enumerate(zip(ts, vals)):
        running_avg = (running_avg * BETA) + (v * (1.0 - BETA))
        diff = v - running_avg
        energy = diff * diff

        ema_trace[idx] = running_avg
        energy_trace[idx] = energy

        if energy > THRESHOLD_OFFSET:
            above_count += 1
        else:
            above_count = 0

        if above_count == 2 and (t - last_peak_ts) > REFRACTORY_MS and v > running_avg:
            last_peak_ts = int(t)
            detected_peaks.append(idx)

    out = df.copy()
    out["Time_s"] = (ts - ts[0]) / 1000.0
    out["EMA_Baseline"] = ema_trace
    out["Squared_Energy"] = energy_trace
    return out, detected_peaks


def simulate_chamber_pwm(time_ms: np.ndarray, peak_times_ms: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Simulate normalized atrial and ventricular PWM LED brightness (0-100%)."""
    atr = np.zeros_like(time_ms, dtype=np.float64)
    ven = np.zeros_like(time_ms, dtype=np.float64)

    for p_ts in peak_times_ms:
        # Atrial contraction pulse at R-peak trigger
        a_mask = (time_ms >= p_ts) & (time_ms < p_ts + ATRIAL_FADE_MS)
        atr[a_mask] = np.maximum(atr[a_mask], 1.0 - (time_ms[a_mask] - p_ts) / ATRIAL_FADE_MS)

        # Ventricular contraction pulse delayed by AV conduction interval
        v_start = p_ts + AV_DELAY_MS
        v_mask = (time_ms >= v_start) & (time_ms < v_start + VENTRICULAR_FADE_MS)
        ven[v_mask] = np.maximum(ven[v_mask], 1.0 - (time_ms[v_mask] - v_start) / VENTRICULAR_FADE_MS)

    return atr * 100.0, ven * 100.0


def main() -> None:
    df = pd.read_csv(DEFAULT_CSV, sep=";")
    processed, peak_idx = run_lumencor_dsp(df)

    # Focus visualization on a crisp 6-second window starting at t = 2.0 s
    window = processed[(processed["Time_s"] >= 2.0) & (processed["Time_s"] <= 8.0)].copy()
    peaks_in_win = [i for i in peak_idx if 2.0 <= processed.loc[i, "Time_s"] <= 8.0]

    peak_ts_all = processed.loc[peak_idx, "Timestamp"].to_numpy()
    rr_ms = np.diff(peak_ts_all)
    valid_rr = rr_ms[(rr_ms >= 350) & (rr_ms <= 1600)]
    mean_bpm = 60_000.0 / valid_rr.mean() if len(valid_rr) > 0 else float("nan")
    print(f"Detected {len(peak_idx)} R-peaks | Mean HR: {mean_bpm:.1f} BPM | Mean RR: {valid_rr.mean():.1f} ms")

    atr_pct, ven_pct = simulate_chamber_pwm(
        window["Timestamp"].to_numpy(dtype=np.float64),
        processed.loc[peaks_in_win, "Timestamp"].to_numpy(dtype=np.float64),
    )

    fig, axes = plt.subplots(3, 1, figsize=(12, 8.5), sharex=True, dpi=180)
    fig.patch.set_facecolor("white")

    # Panel 1: Raw ECG ADC + EMA Baseline + Detected R-Peaks
    ax = axes[0]
    ax.plot(window["Time_s"], window["Value"], color="#1a365d", lw=1.1, label="Raw AD8232 ADC Signal")
    ax.plot(window["Time_s"], window["EMA_Baseline"], color="#718096", lw=1.2, ls="--", label="EMA Baseline (beta = 0.99)")
    ax.scatter(
        processed.loc[peaks_in_win, "Time_s"],
        processed.loc[peaks_in_win, "Value"],
        color="#c53030", s=45, zorder=5, label=f"Detected R-Peaks (Mean HR: {mean_bpm:.1f} BPM)"
    )
    ax.set_ylabel("ADC Counts (12-bit)")
    ax.set_title("1. Real-Time Single-Lead ECG Acquisition & Baseline Tracking (ESP32 + AD8232)")
    ax.set_ylim(600, 4800)
    ax.grid(True, linestyle="--", alpha=0.4)
    ax.legend(loc="upper left", fontsize=8.3, ncol=2)

    # Panel 2: Squared-Energy Amplification & Static Energy Threshold
    ax = axes[1]
    ax.plot(window["Time_s"], window["Squared_Energy"] / 1e6, color="#c53030", lw=1.1, label="Squared Energy (val - EMA)^2")
    ax.axhline(THRESHOLD_OFFSET / 1e6, color="#2f855a", ls="--", lw=1.3, label=f"Energy Threshold ({THRESHOLD_OFFSET/1e6:.3f} x 10^6)")
    ax.set_ylabel("Squared Energy (x10^6)")
    ax.set_title("2. Quadratic QRS Amplification & 2-Sample Confirmation (400 ms Refractory)")
    ax.set_ylim(-0.2, 5.6)
    ax.grid(True, linestyle="--", alpha=0.4)
    ax.legend(loc="upper left", fontsize=8.5)

    # Panel 3: Physiological 4-Chamber PWM Actuation
    ax = axes[2]
    ax.plot(window["Time_s"], atr_pct, color="#dd6b20", lw=1.6, label="Atrial LEDs PWM (GPIO 16, 17 — 160 ms decay)")
    ax.plot(window["Time_s"], ven_pct, color="#2b6cb0", lw=1.6, label="Ventricular LEDs PWM (GPIO 18, 19 — +120 ms AV delay, 400 ms decay)")
    ax.set_ylabel("PWM Duty (%)")
    ax.set_xlabel("Elapsed Recording Time (s)")
    ax.set_title("3. Synchronized 3D Heart Chamber LED Actuation")
    ax.set_ylim(-5, 128)
    ax.grid(True, linestyle="--", alpha=0.4)
    ax.legend(loc="upper left", fontsize=8.5)

    fig.suptitle("LumenCor — Embedded ECG Signal Processing & 3D Cardiac Actuation Pipeline", fontsize=13, fontweight="bold", y=0.98)
    plt.tight_layout(rect=[0, 0, 1, 0.95])
    OUT_FIG.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(OUT_FIG, dpi=180)
    plt.close(fig)
    print(f"Saved ECG pipeline figure to {OUT_FIG}")


if __name__ == "__main__":
    main()
