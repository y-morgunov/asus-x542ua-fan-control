#!/usr/bin/python3 -I
"""Experimental fan controller for one ASUS firmware revision."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time

UNIT = "x542-fan.service"
STATE = Path("/run/x542-fan")
MARK = STATE / "restore-required"
CONFIG = Path("/etc/x542-fan.json")
ACPI = Path("/proc/acpi/call")
TACH = Path("/sys/kernel/debug/ec/ec0/io")
SPEED = 0x548
PROFILES = {
    "silent": [20, 20, 20, 20],
    "balanced": [40, 48, 56, 68],
    "high": [60, 65, 70, 74],
}
TABLES = {
    0x537: ([40, 45, 50, 55, 60, 65, 80, 90], [65, 67, 68, 69, 70, 71]),
    0x597: ([42, 47, 52, 57, 62, 67, 75, 90], [69, 70, 71, 72, 73, 74]),
}
FACTORY = {SPEED: 74, 0x540: 10}
QUIET = {0x540: 40}
for start, (original, modified) in TABLES.items():
    FACTORY.update(enumerate(original, start))
    QUIET.update(reversed(list(enumerate(modified, start))))
SILENT = QUIET.copy()
SILENT.update(enumerate([69, 70, 71, 72, 73, 74], 0x537))
# Lower the thresholds in ascending order before restoring hysteresis.
RESTORE = [SPEED, *sorted(set(QUIET) - {0x540}), 0x540]


def require(condition, reason):
    if not condition:
        raise RuntimeError(reason)


def platform_check():
    root = Path("/sys/class/dmi/id")
    for field, expected in (("sys_vendor", "ASUSTeK COMPUTER INC."),
                            ("product_name", "X542UA"), ("bios_version", "X542UA.308")):
        require((root / field).read_text().strip() == expected, "Unsupported " + field)


def curve(profile, config):
    values = config.get(profile, PROFILES[profile])
    floor = PROFILES["silent"] if profile == "silent" else [22, 30, 39, 52]
    require(isinstance(values, list) and len(values) == 4 and
            all(type(v) is int and low <= v <= 74
                for v, low in zip(values, floor)) and
            values == sorted(values), "Invalid curve for " + profile)
    return values


def goal(temp, values, profile):
    if temp >= (69 if profile == "silent" else 65):
        return None
    return values[sum(temp >= boundary for boundary in (55, 59, 63))]


def hwmon(name):
    for path in Path("/sys/class/hwmon").glob("hwmon*"):
        if (path / "name").read_text().strip() == name:
            return path
    raise RuntimeError("Missing hwmon " + name)


def acpi(method, *args):
    command = r"\_SB.PCI0.LPCB.EC0." + method + " " + " ".join(map(hex, args))
    ACPI.write_text(command)
    return int(ACPI.read_bytes().rstrip(b"\0\n"), 16)


class Hardware:
    def read(self, address):
        value = acpi("RRAM", address)
        require(0 <= value <= 255, "Invalid EC response")
        return value

    def write(self, address, value):
        require((address == SPEED and 20 <= value <= 74) or
                (address in QUIET and value in (QUIET[address], SILENT[address], FACTORY[address])),
                "Invalid EC write")
        if self.read(address) != value:
            require(acpi("WRAM", address, value) == 1, "EC write rejected")
            require(self.read(address) == value, f"Readback failed at {address:#x}")

    def rpm(self):
        with TACH.open("rb", buffering=0) as f:
            data = os.pread(f.fileno(), 2, 0x93)
        require(len(data) == 2, "Short tachometer read")
        count = int.from_bytes(data, "little")
        return round(2156250 / count) if count else 0

    def check_rotation(self):
        time.sleep(1)
        if self.rpm() < 850:
            mode = hwmon("asus") / "pwm1_enable"
            try:
                mode.write_text("0")
                time.sleep(3)
            finally:
                mode.write_text("2")
            require(self.rpm() >= 850, "Check fan immediately: low RPM after recovery")

    def sample(self):
        rpm = self.rpm()
        cpu = int((hwmon("coretemp") / "temp1_input").read_text()) / 1000
        ec = self.read(0x571)
        require(5 <= cpu < 69 and 5 <= ec < 69 and 850 <= rpm <= 6500,
                f"Outside limits: CPU {cpu}, EC {ec}, fan {rpm} rpm")
        require((hwmon("asus") / "pwm1_enable").read_text().strip() == "2",
                "ASUS fan mode changed")
        return max(cpu, ec), rpm


def verify(hw, expected):
    for address, value in expected.items():
        # Firmware adjusts the live speed byte on its own.
        if address != SPEED:
            require(hw.read(address) == value, f"Unexpected EC value at {address:#x}")


def restore(hw, mark):
    if not mark.exists():
        return
    for attempt in range(4):
        errors = []
        for address in RESTORE:
            try:
                hw.write(address, FACTORY[address])
            except Exception as exc:
                errors.append(str(exc))
        try:
            verify(hw, FACTORY)
        except Exception as exc:
            errors.append(str(exc))
        if not errors:
            hw.check_rotation()
            mark.unlink()
            print("Factory tables restored and verified", flush=True)
            return
        time.sleep(0.25)
    raise RuntimeError("RESTORE FAILED: " + ", ".join(errors))


def notify(text):
    address = os.environ["NOTIFY_SOCKET"]
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
        sock.sendto(text.encode(), address if address[0] != "@" else "\0" + address[1:])


def read_profile(selection):
    config = json.loads(CONFIG.read_text()) if CONFIG.exists() else {}
    require(all(k in {*PROFILES, "boot"} for k in config), "Unknown config key")
    name = selection.read_text().strip() if selection.exists() else config.get("boot", "balanced")
    require(name in PROFILES, "Unknown profile")
    return name, curve(name, config)


def select_profile(selection, name):
    pending = selection.with_suffix(".new")
    with (STATE / "selection.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        pending.write_text(name)
        read_profile(pending)
        pending.replace(selection)


def thresholds(hw, profile, previous=None):
    target = SILENT if profile == "silent" else QUIET
    if previous is None:
        changes = target
    else:
        verify(hw, previous)
        # Raise high thresholds first. Lower low thresholds first.
        changes = {a: target[a] for a in sorted(target, reverse=target is SILENT)
                   if target[a] != previous[a]}
    for address, value in changes.items():
        hw.write(address, value)
    verify(hw, target)
    return target


def run(hw, mark, profile, values, selection=None):
    require(not mark.exists(), "Outstanding recovery required")
    verify(hw, FACTORY)
    require(hw.sample()[0] < 55, "Wait until below 55 C")
    mark.touch(exist_ok=False)
    try:
        active = thresholds(hw, profile)
        minimum = 20
        ready = "READY=1\n"
        next_check = 0.0
        while True:
            temp, rpm = hw.sample()
            if time.monotonic() >= next_check:
                verify(hw, active)
                next_check = time.monotonic() + 10
            if selection is not None and selection.exists() and selection.read_text().strip() != profile:
                profile, values = read_profile(selection)
                active = thresholds(hw, profile, active)
                temp, rpm = hw.sample()
            if rpm < 940:
                minimum = 22
            target = goal(temp, values, profile)
            if target is not None:
                target = max(minimum, target)
            current = hw.read(SPEED)
            if target is not None and not target <= current <= target + 1:
                hw.write(SPEED, target)
            notify(f"{ready}WATCHDOG=1\nSTATUS={profile}: {rpm} rpm, {temp:g} C")
            ready = ""
            time.sleep(1)
    finally:
        restore(hw, mark)


def legacy_active():
    return (Path("/run/x542/active").exists() or
            subprocess.run(["systemctl", "is-active", "--quiet", "x542-quiet.service"]).returncode == 0)


def sleep_transition(action):
    sleeping = STATE / "sleeping"
    if action == "resume":
        if sleeping.exists():
            restart = sleeping.read_text() == "active"
            sleeping.unlink()
            require(not MARK.exists(), "Outstanding recovery required")
            if restart:
                subprocess.run(["systemctl", "--no-block", "start", UNIT], check=True)
        return
    # Block new starts before checking the unit, including during recovery.
    sleeping.touch(exist_ok=False)
    try:
        state = subprocess.run(["systemctl", "show", "-p", "ActiveState", "--value", UNIT],
                               capture_output=True, text=True, check=True).stdout.strip()
        if state == "active":
            sleeping.write_text("active")
        if state not in ("inactive", "failed"):
            subprocess.run(["systemctl", "stop", UNIT], check=True)
        require(not MARK.exists(), "Factory recovery incomplete")
    except Exception:
        sleeping.unlink(missing_ok=True)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Only switch an already running controller")
    parser.add_argument("action", choices=["status", *PROFILES, "medium", "factory",
                                           "recover", "daemon", "prepare-sleep", "resume"])
    args = parser.parse_args()
    action = "balanced" if args.action == "medium" else args.action
    if args.live and action not in PROFILES:
        parser.error("--live requires a profile")
    if action == "status":
        subprocess.run(["systemctl", "show", UNIT, "-p", "ActiveState", "-p", "StatusText"])
        print("ASUS hwmon (may be stale):", (hwmon("asus") / "fan1_input").read_text().strip(), "rpm")
        print("CPU:", int((hwmon("coretemp") / "temp1_input").read_text()) / 1000, "C")
        if legacy_active():
            print("Legacy x542-quiet is active")
        return
    require(os.geteuid() == 0, "Run with sudo")
    platform_check()
    STATE.mkdir(mode=0o700, exist_ok=True)
    if action in ("prepare-sleep", "resume"):
        sleep_transition(action)
        return
    require(not legacy_active(), "Stop x542-quiet.service first")
    if action == "factory":
        subprocess.run(["systemctl", "stop", UNIT], check=True)
        require(not MARK.exists(), "Recovery needed: x542-fan recover")
        return
    selection = STATE / "profile"
    if action in PROFILES:
        if args.live:
            require(not (STATE / "sleeping").exists(), "Preparing for sleep")
            require(subprocess.run(["systemctl", "is-active", "--quiet", UNIT]).returncode == 0,
                    "Controller is not active")
            select_profile(selection, action)
            for _ in range(12):
                status = subprocess.check_output(["systemctl", "show", UNIT, "-p", "StatusText",
                                                  "-p", "ActiveState"], text=True)
                if "ActiveState=active" in status.splitlines() and any(
                        line.startswith("StatusText=" + action + ":") for line in status.splitlines()):
                    return
                time.sleep(0.25)
            raise RuntimeError("Profile change not confirmed")
        select_profile(selection, action)
        subprocess.run(["systemctl", "restart", UNIT], check=True)
        return
    with (STATE / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        hw = Hardware()
        if action == "recover":
            restore(hw, MARK)
            return
        require(Path("/sys/module/ec_sys/parameters/write_support").read_text().strip() == "N",
                "ec_sys must be read only")
        require("NOTIFY_SOCKET" in os.environ, "Start via systemd")
        profile, values = read_profile(selection)
        run(hw, MARK, profile, values, selection)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        sys.exit(f"x542-fan: {error}")
