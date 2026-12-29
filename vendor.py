"""Whitelisted driver options. Probe vendor libraries outside the desktop process."""

import multiprocessing as mp
import re
import shutil

from engine import SYSTEM, Setting

FPS = {
    0: "Off",
    **{n: f"{n} FPS" for n in (30, 60, 75, 90, 117, 120, 141, 144, 162, 165, 177, 180, 237, 240, 360)},
}
NV = {
    "cache": (
        "Shader disk cache",
        "Avoid repeated compilation if shaders are being evicted. Can consume substantial disk space.",
        {0: "Off", 10240: "10 GB", 16384: "16 GB", 102400: "100 GB", 0xFFFFFFFF: "Unlimited"},
    ),
    "limit": (
        "Frame rate limit",
        "Cap rendered frames to reduce heat and leave GPU headroom. Use one limiter at a time. A low cap reduces peak FPS.",
        FPS,
    ),
    "background": (
        "Idle application frame limit",
        "NVIDIA decides when an application is idle. This can limit a game during periods without input.",
        {0: "Off", 30: "30 FPS", 60: "60 FPS"},
    ),
    "power": (
        "Power management",
        "Maximum performance favours clocks during 3D applications. It can raise power draw, fan speed and heat. Check sustained performance.",
        {
            5: "Normal / optimal",
            1: "Prefer maximum performance",
            2: "Driver controlled",
            0: "Adaptive",
            3: "Consistent performance",
            4: "Minimum power",
        },
    ),
    "texture": (
        "Texture filtering",
        "Performance modes trade image quality for throughput. Check distant textures and shimmering while moving.",
        {0: "Quality", 10: "Performance", 20: "High performance", 0xFFFFFFF6: "High quality"},
    ),
    "refresh": (
        "Preferred refresh rate",
        "Request the highest supported refresh rate in compatible games. Desktop refresh and display cable limits still apply.",
        {0: "Application controlled", 1: "Highest available"},
    ),
    "threads": (
        "OpenGL threading",
        "Auto lets the driver decide. Compare forced threading only for an OpenGL workload. Some older titles can stutter.",
        {0: "Auto", 1: "On", 2: "Off"},
    ),
    "vsync": (
        "Vertical sync",
        "Application control lets each game choose. Forced on can add latency. Off can introduce tearing.",
        {0x60925292: "Application controlled", 0x08416747: "Off", 0x47814940: "On"},
    ),
}
AMD = {
    "lag": (
        "Radeon Anti-Lag",
        "Reduce CPU queuing in supported GPU-bound games. Test responsiveness and frame pacing. Conflicts with Chill.",
    ),
    "chill": (
        "Radeon Chill",
        "Vary frame rate with activity to reduce power. Uses existing driver limits. Disable Anti-Lag and Boost first.",
    ),
    "boost": (
        "Radeon Boost",
        "Reduce rendering resolution during movement in supported games. Watch for detail loss. Conflicts with Chill.",
    ),
    "sharpen": (
        "Radeon Image Sharpening",
        "Use the current driver sharpening strength. Avoid doubling up with in-game sharpening. Check halos around edges.",
    ),
    "sync": (
        "Enhanced Sync",
        "Test tear reduction above the display refresh rate. Revert if frame pacing or flicker worsens.",
    ),
}


def worker(pipe, vendor, edit):
    try:
        from driver_api import inspect_driver

        pipe.send((True, inspect_driver(vendor, edit)))
    except Exception as exc:
        pipe.send((False, (isinstance(exc, PermissionError), str(exc))))
    finally:
        pipe.close()


def query(vendor, edit=None):
    ctx = mp.get_context("spawn")
    receive, send = ctx.Pipe(duplex=False)
    child = ctx.Process(target=worker, args=(send, vendor, edit))
    child.start()
    send.close()
    try:
        if not receive.poll(25):
            raise RuntimeError("Driver did not respond in time. Check the vendor control panel.")
        try:
            ok, data = receive.recv()
        except EOFError as exc:
            raise RuntimeError(
                "Driver session ended unexpectedly. Check the vendor control panel."
            ) from exc
        if not ok:
            denied, message = data
            raise (PermissionError if denied else RuntimeError)(message)
        return data
    finally:
        receive.close()
        child.join(2)
        if child.is_alive():
            child.terminate()
            child.join()


def probe():
    result = {}
    for vendor, file in [("nv", "nvapi64.dll"), ("amd", "amdadlx64.dll")]:
        if (SYSTEM / file).is_file():
            try:
                result[vendor] = query(vendor)
            except Exception as exc:
                result[vendor] = str(exc)
    return result


def choices(key):
    if key in AMD:
        return {False: "Off", True: "On"}
    if key == "power":
        return {k: v for k, v in NV[key][2].items() if k in (1, 5)}
    return NV[key][2]


def valid(key, value):
    if key in AMD:
        return type(value) is bool
    if type(value) is list and len(value) == 2 and value[0] is None and value[1] is False:
        return key in NV
    if (
        type(value) is not list
        or len(value) != 2
        or type(value[0]) is not int
        or type(value[1]) is not bool
    ):
        return False
    if key == "cache":
        return 0 <= value[0] <= 0xFFFFFFFF
    if key in ("limit", "background"):
        return 0 <= value[0] <= 1023
    return value[0] in NV[key][2]


class DriverSetting(Setting):
    def __init__(self, device, key, choice):
        amd = key in AMD
        if (amd and not re.fullmatch("[a-f0-9]{20}", device)) or (not amd and device != "base"):
            raise ValueError("Unknown graphics device.")
        if type(choice) is not int or choice not in choices(key):
            raise ValueError("Unsupported graphics preference.")
        self.vendor = "amd" if amd else "nv"
        self.device, self.key = device, key
        title, why = (AMD if amd else NV)[key][:2]
        brand = "AMD" if amd else "NVIDIA"
        super().__init__(
            f"driver:{device}:{key}:{choice}",
            "Graphics",
            f"{brand} · {title}",
            why,
            brand,
            "gpu",
            "driver",
            (device, key),
            bool(choice) if amd else [choice, False],
            "Global driver setting. Close games and other tuning tools before applying. Per-game overrides may take precedence. Restart the game and verify.",
        )

    def location(self):
        return (
            "NVIDIA · global base profile"
            if self.vendor == "nv"
            else "AMD · global 3D settings · " + self.device[:8]
        )

    def applies(self, pc):
        if self.key == "cache" and self.target[0]:
            mb = self.target[0]
            return mb != 0xFFFFFFFF and shutil.disk_usage(SYSTEM.anchor).free > (mb + 8192) * 2**20
        if self.key == "power" and self.target[0] == 1:
            return pc.get("desktop") is True
        return True

    def _query(self, edit=None):
        if self.scope == "machine":
            from driver_api import inspect_driver
            from elevation import authorized

            if not authorized():
                raise PermissionError("Administrator session required.")
            return inspect_driver(self.vendor, edit)
        return query(self.vendor, edit)

    def read(self):
        for token, key, value, name in self._query():
            if (token, key) == self.where and valid(key, value):
                if getattr(self, "driver", name) != name:
                    raise ValueError("The driver changed since review.")
                self.driver = name
                return value
        raise ValueError("The driver setting or original device is unavailable.")

    def describe(self, value):
        if not valid(self.key, value):
            raise ValueError("Unrecognised driver value.")
        if self.vendor == "amd":
            return choices(self.key)[value]
        if value[0] is None:
            return "No override (driver default unknown)"
        unit = "MB" if self.key == "cache" else "FPS"
        label = NV[self.key][2].get(value[0], f"{value[0]} {unit}")
        return label + (" (inherited)" if value[1] else "")

    def write_checked(self, value, expected):
        if (
            not valid(self.key, value)
            or not valid(self.key, expected)
            or self.target not in (value, expected)
        ):
            raise ValueError("Unrecognised driver transition.")
        if value == self.target and self.vendor == "nv":
            from machine import capabilities

            if not self.applies(capabilities()):
                raise ValueError("Power or disk requirements no longer met.")
        self._query((self.device, self.key, expected, value))

    def write(self, value):
        raise ValueError("Use a reviewed change.")


def resolve(key):
    _, device, option, value = key.split(":")
    return DriverSetting(device, option, int(value))
