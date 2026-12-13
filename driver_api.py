"""Small x64 bindings for NVIDIA NVAPI DRS and AMD ADLX. Run inside a short-lived worker."""

import ctypes as c
import hashlib
from contextlib import contextmanager

from engine import SYSTEM

PTR = c.c_void_p
UINT = c.c_uint32
NV_IDS = {
    "texture": 0x00CE2691,
    "refresh": 0x0064B541,
    "threads": 0x20C1221E,
    "limit": 0x10835002,
    "background": 0x10835016,
    "power": 0x1057EB71,
    "vsync": 0x00A879CF,
}
# (IADLX3DSettingsServices getter, feature SetEnabled) from SDK/Include/I3DSettings.h
AMD_SLOTS = {"lag": (3, 5), "chill": (4, 8), "boost": (5, 7), "sharpen": (6, 7), "sync": (7, 5)}


def identity(raw):
    return hashlib.sha256(raw).hexdigest()[:20]


class NVValue(c.Structure):
    # NVDRS_SETTING_V1 uses pack(4) and 4100-byte binary unions.
    _pack_ = 4
    _fields_ = [
        ("version", UINT),
        ("name", c.c_wchar * 2048),
        ("key", UINT),
        ("kind", UINT),
        ("location", UINT),
        ("builtin", UINT),
        ("valid", UINT),
        ("default", UINT * 1025),
        ("current", UINT * 1025),
    ]


class Nvidia:
    def __init__(self):
        self.lib = c.CDLL(str(SYSTEM / "nvapi64.dll"))
        self.query = self.lib.nvapi_QueryInterface
        self.query.restype = PTR
        self.query.argtypes = [UINT]
        self.session = PTR()
        self.profile = PTR()

    def call(self, code, *args):
        address = self.query(code)
        if not address:
            raise RuntimeError("NVIDIA driver does not support this operation.")
        func = c.CFUNCTYPE(c.c_int, *[UINT if isinstance(a, int) else PTR for a in args])(address)
        status = func(*args)
        if status:
            raise RuntimeError(
                f"NVIDIA driver returned {status}. Check access and close other profile editors."
            )

    @contextmanager
    def open(self):
        self.call(0x0150E828)
        try:
            self.call(0x0694D52E, c.byref(self.session))
            self.call(0x375DBD6B, self.session)
            self.call(0xDA8466A0, self.session, c.byref(self.profile))
            yield self
        finally:
            try:
                if self.session.value:
                    self.call(0xDAD9CFF8, self.session)
            finally:
                self.call(0xD22BDD7E)

    def read(self, key):
        entry = NVValue()
        entry.version = c.sizeof(entry) | (1 << 16)
        self.call(0x73BF8338, self.session, self.profile, NV_IDS[key], c.byref(entry))
        if entry.kind != 0 or entry.key != NV_IDS[key]:
            raise RuntimeError("Unsupported NVIDIA setting type.")
        return [entry.current[0], bool(entry.builtin or entry.location)]

    def write(self, key, desired):
        if desired[1]:
            self.call(0x53F0381E, self.session, self.profile, NV_IDS[key])
        else:
            entry = NVValue()
            entry.version = c.sizeof(entry) | (1 << 16)
            entry.key = NV_IDS[key]
            entry.current[0] = desired[0]
            self.call(0x577DD202, self.session, self.profile, c.byref(entry))
        self.call(0xFCBC7E14, self.session)


def method(obj, slot, *args):
    if not obj or not obj.value:
        raise RuntimeError("AMD interface unavailable.")
    table = c.cast(obj, c.POINTER(c.POINTER(PTR))).contents
    signature = c.WINFUNCTYPE(
        c.c_int, PTR, *[type(a) if isinstance(a, (UINT, c.c_ubyte)) else PTR for a in args]
    )
    return signature(table[slot])(obj, *args)


def check(status):
    if status not in (0, 1, 2):
        raise RuntimeError(f"AMD ADLX returned {status}. This feature or driver may be unsupported.")


class Radeon:
    def __init__(self):
        self.lib = c.CDLL(str(SYSTEM / "amdadlx64.dll"))
        self.refs = []

    def get(self, parent, slot, *args):
        obj = PTR()
        check(method(parent, slot, *args, c.byref(obj)))
        if not obj.value:
            raise RuntimeError("Missing AMD interface.")
        self.refs.append(obj)
        return obj

    @contextmanager
    def open(self):
        system = PTR()
        version = c.c_uint64()
        check(self.lib.ADLXQueryFullVersion(c.byref(version)))
        check(self.lib.ADLXInitialize(version, c.byref(system)))
        try:
            self.gpus = self.get(system, 1)
            self.features = self.get(system, 7)
            yield self
        finally:
            for obj in reversed(self.refs):
                method(obj, 1)
            self.lib.ADLXTerminate()

    def devices(self):
        for index in range(min(16, method(self.gpus, 3))):
            gpu = self.get(self.gpus, 11, UINT(index))
            name, pnp = c.c_char_p(), c.c_char_p()
            check(method(gpu, 7, c.byref(name)))
            check(method(gpu, 9, c.byref(pnp)))
            if pnp.value:
                yield gpu, identity(pnp.value), name.value.decode("utf8", "replace")

    def feature(self, gpu, key):
        obj = self.get(self.features, AMD_SLOTS[key][0], gpu)
        supported = c.c_ubyte()
        check(method(obj, 3, c.byref(supported)))
        if not supported.value:
            raise RuntimeError("Not available on this GPU.")
        return obj

    def read(self, gpu, key):
        enabled = c.c_ubyte()
        check(method(self.feature(gpu, key), 4, c.byref(enabled)))
        return bool(enabled.value)

    def write(self, gpu, key, value):
        if value and key in ("lag", "boost", "chill"):
            for other in ("lag", "boost") if key == "chill" else ("chill",):
                try:
                    active = self.read(gpu, other)
                except RuntimeError:
                    continue
                if active:
                    raise ValueError(
                        "Radeon Chill conflicts with Anti-Lag and Boost. Review those settings first."
                    )
        obj = self.feature(gpu, key)
        check(method(obj, AMD_SLOTS[key][1], c.c_ubyte(value)))


def inspect_driver(vendor, edit=None):
    result = []
    if vendor == "nv":
        with Nvidia().open() as api:
            if edit:
                token, key, expected, desired = edit
                if token != "base" or api.read(key) != expected:
                    raise ValueError("NVIDIA profile changed since review.")
                api.write(key, desired)
                return
            for key in NV_IDS:
                try:
                    result.append(("base", key, api.read(key), "NVIDIA"))
                except RuntimeError:
                    continue
    elif vendor == "amd":
        with Radeon().open() as api:
            for gpu, token, name in api.devices():
                if edit:
                    if token != edit[0]:
                        continue
                    _, key, expected, desired = edit
                    if api.read(gpu, key) != expected:
                        raise ValueError("AMD setting changed since review.")
                    api.write(gpu, key, desired)
                    return
                for key in AMD_SLOTS:
                    try:
                        result.append((token, key, api.read(gpu, key), name))
                    except RuntimeError:
                        continue
            if edit:
                raise ValueError("The selected AMD device is no longer present.")
    return result
