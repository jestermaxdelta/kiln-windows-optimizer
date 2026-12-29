"""Windows SDK WinUser.h. Persist only the reviewed field, then update the session."""

import ctypes as c

# GET, SET, DWORD count, field, mask. Accessibility shortcuts own HOTKEYACTIVE only.
FIELDS = {
    "MinAnimate": (72, 73, 2, 1, None),
    "DragFullWindows": (38, 37, 1, 0, None),
    "MenuShowDelay": (106, 107, 1, 0, None),
    "extra:input-keyboard-repeat-rate": (10, 11, 1, 0, None),
    "extra:input-keyboard-repeat-delay": (22, 23, 1, 0, None),
    "extra:input-mouse-acceleration-off": (3, 4, 3, 2, None),
    "extra:input-sticky-keys-shortcut": (58, 59, 2, 1, 4),
    "extra:input-filter-keys-shortcut": (50, 51, 6, 1, 4),
    "extra:input-toggle-keys-shortcut": (52, 53, 2, 1, 4),
    "extra:input-inactive-window-scroll-off": (0x201C, 0x201D, 1, 0, None),
}


def spi(action, size, pointer):
    if not c.windll.user32.SystemParametersInfoW(action, size, pointer, 0):
        raise OSError("Windows could not access this desktop preference.")


def snapshot(key):
    get, _, count, index, mask = FIELDS[key]
    data = (c.c_uint * count)()
    size = c.sizeof(data) if index == 1 else 0
    if size:
        data[0] = size
    spi(get, size, data)
    return data, size, data[index] if mask is None else data[index] & mask


def field(key, value):
    mask = FIELDS[key][-1]
    return int(value[1]) if mask is None else int(value[1]) & mask


def activate(key, target, expected):
    get, action, count, index, mask = FIELDS[key]
    data, size, live = snapshot(key)
    if live == target:
        return
    if live != expected:
        raise ValueError("Desktop preference changed outside Kiln.")
    if count > 1:
        data[index] = target if mask is None else (data[index] & ~mask) | (target & mask)
        spi(action, size, data)
    elif action == 0x201D:
        # SPI_SETMOUSEWHEELROUTING consumes the option in pvParam. Passing
        # the address of a DWORD is rejected as an unknown routing option.
        spi(action, 0, c.c_void_p(target))
    else:
        spi(action, target, None)
    # SPIF_UPDATEINIFILE also rewrites unrelated flags. Keep storage separate.
    c.windll.user32.SendMessageTimeoutW(0xFFFF, 0x1A, action, None, 2, 200, None)
    if snapshot(key)[2] != target:
        raise ValueError("The live Windows preference did not change.")
