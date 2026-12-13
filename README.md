# ASUS X542UA Fan Control

**[Инструкция на русском](README.ru.md)** · [EC research / Исследование EC](EC.md)

Experimental Linux fan control for **ASUS X542UA, BIOS X542UA.308 only**. A prototype on one laptop reached about 1,040–1,100 rpm under light load, down from about 3,000 rpm. The firmware can still override the controller. RPM is measured, noise is not.

**Hardware risk.** This tool writes undocumented embedded controller (EC) registers. A wrong value or failed restore can stop cooling. Stay at the machine during testing. If rotation stops, temperature keeps rising or recovery fails, stop the workload and shut down normally. Do not rely on the watchdog if Linux or ACPI has frozen. Service startup, factory restoration and an isolated sleep handler cycle were tested on one laptop. The upper curve, real suspend and cold boot with autostart remain untested.

## Install

Requires systemd, Python 3.10+ at /usr/bin/python3, coretemp, asus-wmi, debugfs, ec_sys with writes disabled and an acpi_call module built for the running kernel. On Arch with linux-lts the matching package is acpi_call-lts. Verify both modules after kernel upgrades. Do not run any other EC writer or /proc/acpi/call client concurrently, even for reads.

```sh
modinfo acpi_call
modinfo ec_sys
python3 -m unittest -v
sudo ./install.sh
x542-fan status
```

Installation preserves existing JSON and enables the sleep helper. Profile startup is separate. Before upgrading, run `sudo x542-fan factory` and verify restoration in the journal. If migrating from the temporary prototype, run `sudo systemctl stop x542-quiet` and check for **factory verified** in `sudo journalctl -u x542-quiet -n 15` before proceeding.

## Use

```sh
sudo x542-fan silent
watch -n 2 x542-fan status
# Press Ctrl+C to exit watch. The service keeps running.
sudo x542-fan balanced
sudo x542-fan factory
```

Start below 55 °C. Watch the live **StatusText** while active. ASUS hwmon can retain the previous reading when the tachometer reports zero. Allow up to two minutes for the fan to slow. Factory stops the service and triggers restoration. Check `sudo journalctl -u x542-fan -n 20` for **Factory tables restored and verified**. If a pending recovery remains, use `sudo x542-fan recover` with the service stopped and check cooling immediately.

## Profiles and startup

Edit /etc/x542-fan.json and reselect the profile. Four integers are EC control values, not percentages or rpm. Use nondecreasing values up to 74, no lower than the Silent row. Both profiles use the same temperature tables. Balanced is a more conservative preset that has not been measured on the laptop.

| Profile | Below 55 °C | 55–58 °C | 59–62 °C | 63–64 °C |
|---|---:|---:|---:|---:|
| silent | 22 | 30 | 39 | 52 |
| balanced | 40 | 48 | 56 | 68 |

At 65 °C the daemon stops adjusting speed. At 69 °C, below 850 rpm, on sensor failure or detected table drift it exits and attempts recovery. systemd retries recovery on exit if needed and watches for an 8-second stall. Before sleep, `x542-fan-sleep.service` stops the controller. Incomplete recovery can prevent sleep. On wake it starts the previous profile only if the service was active before sleep. Fan control stays off in factory mode until manual startup or reboot. A failed safety check leaves the service stopped. Check `sudo journalctl -b -u x542-fan -u x542-fan-sleep` before retrying.

Startup is opt-in. After supervised testing, set `"boot": "silent"` in `/etc/x542-fan.json` for quiet startup. The sample defaults to balanced.

```sh
sudo x542-fan silent
sudo systemctl enable x542-fan.service
systemctl is-enabled x542-fan x542-fan-sleep
x542-fan status
```

Manual selections last for the current boot. At the next boot the service loads modules and uses the JSON **boot** profile. Verify with `x542-fan status`. Factory alone leaves autostart enabled. Use `sudo systemctl disable --now x542-fan` to stop and disable. Remove with `sudo ./uninstall.sh`. The configuration and kernel modules are retained.
