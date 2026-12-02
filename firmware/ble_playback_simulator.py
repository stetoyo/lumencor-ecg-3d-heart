"""
BLE ECG Playback Simulator for ESP32-WROOM-32 (MicroPython).

Replays a recorded CSV ECG trace uploaded to the ESP32 flash filesystem over
Bluetooth Low Energy (Nordic UART Service) at 333 Hz, enabling mobile app
debugging and LED synchronization tests without live human electrodes.
"""

import os
import time
import ubluetooth


class BLEUART:
    """Minimal Bluetooth Low Energy Nordic UART Service (NUS) peripheral."""

    def __init__(self, name: str = "ESP32-PLAYBACK"):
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
        if event == 1:
            self._conn_handle, _, _ = data
            print("Phone connected. Streaming recorded ECG...")
        elif event == 2:
            self._conn_handle = None
            print("Disconnected. Advertising again...")
            self._advertise(self.name)

    def send(self, payload: str) -> None:
        if self._conn_handle is not None:
            try:
                self.ble.gatts_notify(self._conn_handle, self._tx_handle, payload)
            except Exception:
                pass


FILENAME = "ecg_data_v5_6.csv"
FREQUENCY_HZ = 333
DELAY_MS = int(1000 / FREQUENCY_HZ)

ble = BLEUART("ESP32-PLAYBACK")


def run_simulation() -> None:
    """Continuously stream ECG ADC samples from CSV over BLE UART."""
    print(f"Opening {FILENAME} for BLE playback...")
    try:
        os.stat(FILENAME)
    except OSError:
        print(f"ERROR: {FILENAME} not found on ESP32 flash. Upload the CSV to '/' first.")
        return

    while True:
        with open(FILENAME, "r") as f:
            header = f.readline()
            sep = ";" if ";" in header else ","
            for line in f:
                line = line.strip()
                if not line:
                    continue
                parts = line.split(sep)
                if len(parts) >= 2:
                    ble.send(f"{parts[1]}\n")
                    time.sleep_ms(DELAY_MS)
        print("Reached end of recording. Restarting loop...")
        time.sleep(1)


if __name__ == "__main__":
    run_simulation()
