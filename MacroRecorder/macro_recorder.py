"""Macro Recorder: อัดเมาส์/คีย์บอร์ดแล้วเล่นซ้ำ (Windows, macOS)

F8 = เริ่ม/หยุดอัด, F9 = เริ่ม/หยุดเล่น  (ระหว่างเล่น กดปุ่มไหนก็หยุดทันที)
บน Mac ปกติต้องกด Fn ร่วมด้วย
"""
import contextlib
import json
import os
import queue
import sys
import threading
import time
from datetime import datetime

if sys.platform == "win32":
    # ต้องตั้งก่อนสร้างหน้าต่างหรือ hook ไม่งั้นพิกัดเพี้ยนบนจอที่ตั้ง scale 125%/150%
    import ctypes
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except (AttributeError, OSError):
        pass

from PIL import Image, ImageDraw, ImageGrab
from pynput import keyboard, mouse

MAC = sys.platform == "darwin"
KeyListener, MouseListener = keyboard.Listener, mouse.Listener

if MAC:
    import HIServices
    import Quartz
    from AppKit import NSApplication
    from pynput.keyboard import _darwin

    # Listener ไม่ได้ใช้ค่านี้ แต่การอ่านผังแป้นนอก main thread ทำให้ macOS ปิดแอปทิ้ง
    _darwin.keycode_context = lambda: contextlib.nullcontext()

    class _KeepAlive:
        """macOS ปิด event tap เมื่อเครื่องช้า ต้องเปิดคืน ไม่งั้นปุ่มหยุดจะใช้ไม่ได้"""

        def _create_event_tap(self):
            self._tap = super()._create_event_tap()
            return self._tap

        def _handler(self, proxy, event_type, event, refcon):
            if event_type in (Quartz.kCGEventTapDisabledByTimeout,
                              Quartz.kCGEventTapDisabledByUserInput):
                Quartz.CGEventTapEnable(self._tap, True)
                return event
            return super()._handler(proxy, event_type, event, refcon)

    class KeyListener(_KeepAlive, keyboard.Listener):
        pass

    class MouseListener(_KeepAlive, mouse.Listener):
        pass

FORMAT_VERSION = 1
MOVE_INTERVAL = 0.01   # เก็บตำแหน่งเมาส์ไม่ถี่กว่านี้ (วินาที)
THUMB_SIZE = (112, 63)
MIN_GAP = 0.05         # เว้นระหว่างรอบอย่างน้อยเท่านี้ กันวนรัวจนเครื่องค้าง
HOTKEYS = {keyboard.Key.f8: "record", keyboard.Key.f9: "play"}
HOTKEY_VKS = {0x77: "record", 0x78: "play"}   # Windows
MAC_HOTKEY_VKS = (0x64, 0x65)
REC_KEY, PLAY_KEY = ("Fn+F8", "Fn+F9") if MAC else ("F8", "F9")


# ---------- macro data ----------

def key_to_dict(key):
    if isinstance(key, keyboard.Key):
        return {"name": key.name}
    char = key.char if key.char and len(key.char) == 1 else None
    return {"vk": key.vk, "char": char}


def key_ident(key):
    """ตัวตนของปุ่มที่ไม่เปลี่ยนตาม Shift (vk 0 คือปุ่ม A บน Mac)"""
    vk = getattr(key, "vk", None)
    return key if vk is None else vk


def key_from_dict(d):
    if "name" in d:
        return keyboard.Key[d["name"]]
    if d.get("vk") is not None:
        # ใช้ vk ก่อน char เพื่อให้ Ctrl+C ฯลฯ และแป้นไทยเล่นกลับเป็นปุ่มเดิม
        return keyboard.KeyCode(vk=int(d["vk"]), char=d.get("char"))
    if not isinstance(d.get("char"), str) or len(d["char"]) != 1:
        raise ValueError("ปุ่มไม่ถูกต้อง")
    return keyboard.KeyCode.from_char(d["char"])


def _int(value, limit=2**31):
    if type(value) is not int or abs(value) >= limit:
        raise ValueError(f"ตัวเลขไม่ถูกต้อง: {value!r:.40}")


def _check_event(e, last):
    t, kind = e["t"], e["type"]
    if type(t) not in (int, float) or not last <= t < 1e9:
        raise ValueError(f"เวลาไม่ถูกต้อง: {t!r:.40}")
    if kind in ("key", "click") and type(e["down"]) is not bool:
        raise ValueError("down ต้องเป็น true/false")
    if kind == "key":
        d = e["key"]
        if "name" not in d:
            if d.get("vk") is not None:
                _int(d["vk"], 2**32)
            if d.get("char") is not None and (type(d["char"]) is not str or len(d["char"]) != 1):
                raise ValueError("char ต้องเป็นอักขระเดียว")
        key_from_dict(d)
    elif kind in ("move", "click", "scroll"):
        _int(e["x"]), _int(e["y"])
        if kind == "click":
            mouse.Button[e["button"]]
        elif kind == "scroll":
            _int(e["dx"], 10000), _int(e["dy"], 10000)
    else:
        raise ValueError(f"ไม่รู้จักชนิด {kind!r:.40}")
    return t


def validate_events(events):
    """ตรวจทั้งไฟล์ก่อนใช้ สิ่งที่ผ่านตรงนี้ต้องเล่นและสรุปได้โดยไม่พัง"""
    if not isinstance(events, list) or not events:
        raise ValueError("ไม่มีเหตุการณ์ในมาโคร")
    last = 0
    for i, e in enumerate(events, 1):
        try:
            last = _check_event(e, last)
        except (KeyError, TypeError, ValueError, AttributeError) as err:
            raise ValueError(f"เหตุการณ์ที่ {i} ไม่ถูกต้อง: {err}") from err
    return events


def _clean_name(name):
    # รวม surrogate pair และแทนตัวที่ไม่มีคู่ ไม่งั้นแสดงผลไม่ได้
    return name.encode("utf-16", "surrogatepass").decode("utf-16", "replace").strip()


def save_macro(path, events, screen, name=""):
    # เขียนไฟล์ชั่วคราวก่อน ถ้าดิสก์เต็มกลางทางไฟล์เดิมจะไม่เสีย
    tmp = f"{path}.tmp"
    try:
        # ASCII ล้วน เพราะอีโมจิที่อัดบน Windows มาเป็น surrogate ซึ่งเขียนเป็น UTF-8 ไม่ได้
        with open(tmp, "w", encoding="ascii") as f:
            json.dump({"version": FORMAT_VERSION, "platform": sys.platform, "name": _clean_name(name),
                       "screen": list(screen), "events": events}, f, indent=1)
        os.replace(tmp, path)
    except OSError:
        with contextlib.suppress(OSError):
            os.remove(tmp)
        raise


def load_macro(path):
    """คืน (events, screen, name)"""
    with open(path, encoding="utf-8") as f:
        try:
            data = json.load(f)
        except RecursionError as err:
            raise ValueError("ไฟล์ซ้อนกันลึกเกินไป") from err
    if not isinstance(data, dict) or data.get("version") != FORMAT_VERSION:
        raise ValueError("ไม่ใช่ไฟล์มาโครของโปรแกรมนี้")
    if data.get("platform", sys.platform) != sys.platform:
        # รหัสปุ่มต่างกันคนละชุด เล่นไปจะกดผิดปุ่ม
        raise ValueError("มาโครนี้อัดจากระบบปฏิบัติการอื่น ต้องอัดใหม่บนเครื่องนี้")
    screen = data.get("screen") or []
    if screen and (type(screen) is not list or [type(v) for v in screen] != [int, int]):
        raise ValueError("ขนาดจอไม่ถูกต้อง")
    return validate_events(data.get("events")), tuple(screen), _clean_name(str(data.get("name") or ""))


# ---------- history ----------

def default_history_dir():
    home = os.path.expanduser("~")
    base = (os.path.join(home, "Library", "Application Support") if MAC
            else os.environ.get("APPDATA") or os.path.join(home, ".local", "share"))
    return os.path.join(base, "MacroRecorder", "history")


def grab_screen():
    if MAC and not Quartz.CGPreflightScreenCaptureAccess():
        return None
    try:
        return ImageGrab.grab()
    except Exception:   # ภาพเป็นแค่ของแถม จับไม่ได้ก็ต้องอัดต่อได้
        return None


def make_thumbnail(image, events, screen):
    """ย่อภาพหน้าจอ แล้วจุดสีแดงตรงที่คลิก"""
    thumb = Image.new("RGB", THUMB_SIZE, "#202020")
    small = image.convert("RGB")
    small.thumbnail(THUMB_SIZE)
    left, top = (THUMB_SIZE[0] - small.width) // 2, (THUMB_SIZE[1] - small.height) // 2
    thumb.paste(small, (left, top))
    draw = ImageDraw.Draw(thumb)
    for e in events:
        if e["type"] == "click" and e["down"]:
            x = left + e["x"] * small.width / screen[0]   # จอ Retina ภาพใหญ่กว่าพิกัด
            y = top + e["y"] * small.height / screen[1]
            draw.ellipse((x - 3, y - 3, x + 3, y + 3), fill="#ff3030", outline="white")
    return thumb


class History:
    """มาโครที่เคยอัด เก็บเป็น <id>.json คู่กับภาพ <id>.png"""

    def __init__(self, folder):
        self.folder = folder

    def path(self, ident, ext=".json"):
        return os.path.join(self.folder, ident + ext)

    def ids(self):
        """ใหม่สุดก่อน"""
        try:
            names = os.listdir(self.folder)
        except OSError:
            return []
        return sorted((n[:-5] for n in names if n.endswith(".json")), reverse=True)

    def add(self, events, screen, name="", image=None):
        os.makedirs(self.folder, exist_ok=True)
        while True:
            ident = datetime.now().strftime("%Y%m%d-%H%M%S-%f")   # เรียงชื่อ = เรียงเวลา
            if not os.path.exists(self.path(ident)):
                break
            time.sleep(0.001)   # นาฬิกา Windows เดินทีละหลายมิลลิวินาที
        save_macro(self.path(ident), events, screen,
                   name or time.strftime("มาโคร %d/%m/%Y %H:%M:%S"))
        if image is not None:
            try:
                make_thumbnail(image, events, screen).save(self.path(ident, ".png"))
            except OSError:
                pass
        return ident

    def rename(self, ident, name):
        events, screen, _ = load_macro(self.path(ident))
        save_macro(self.path(ident), events, screen, name)

    def delete(self, ident):
        with contextlib.suppress(FileNotFoundError):
            os.remove(self.path(ident))
        with contextlib.suppress(OSError):   # ภาพที่ลบไม่ได้ไม่มีผลอะไร
            os.remove(self.path(ident, ".png"))


# ---------- step summary ----------

MODIFIERS = {"ctrl": "Ctrl", "alt": "Option" if MAC else "Alt", "alt_gr": "AltGr",
             "shift": "Shift", "cmd": "Cmd" if MAC else "Win"}
BUTTONS = {"left": "ซ้าย", "right": "ขวา", "middle": "กลาง"}
WAIT_SHOWN = 1.0       # แสดง "รอ" เมื่อเว้นนานกว่านี้ (วินาที)
DOUBLE_CLICK = 0.5
DRAG_DISTANCE = 5


def _key_label(d):
    vk, char = d.get("vk"), d.get("char")
    if "name" in d:
        return d["name"].replace("_", " ").title()
    if char and ord(char) < 27:
        return chr(ord(char) + 64)   # Ctrl+C มาเป็นอักขระควบคุม \x03
    if sys.platform == "win32" and vk is not None and (0x30 <= vk <= 0x39 or 0x41 <= vk <= 0x5A):
        return chr(vk)
    return char.upper() if char and char.isprintable() else (
        f"ปุ่ม #{vk}" if vk is not None else "อักขระพิเศษ")


def _modifier(d):
    """ctrl_l, ctrl_r -> ctrl ; ไม่ใช่ปุ่มร่วม -> None"""
    name = d.get("name", "")
    group = name if name == "alt_gr" else name.split("_")[0]
    return group if group in MODIFIERS else None


def describe(events):
    """สรุปมาโครเป็นขั้นตอนที่คนอ่านได้ คืน [(เวลาเริ่ม, ข้อความ)]"""
    steps = []             # [เวลาเริ่ม, ชนิด, ข้อมูล]
    mods = {}              # ชื่อปุ่มร่วมที่กดค้าง -> [กลุ่ม, เวลากด, ใช้คู่กับอย่างอื่นแล้วหรือยัง]
    pressed = {}           # ปุ่มเมาส์ที่กดค้าง -> (ขั้นตอน, เวลา, x, y)
    keys = {}              # ปุ่มพิเศษที่กดค้าง -> (ขั้นตอน, เวลา)
    last_t, last_move = 0.0, None

    def groups():
        found = {m[0] for m in mods.values()}
        # Windows ส่ง AltGr มาเป็น Ctrl+AltGr
        return found - {"ctrl"} if "alt_gr" in found else found

    def prefix():
        for m in mods.values():
            m[2] = True
        held = groups()
        return "".join(MODIFIERS[g] + "+" for g in MODIFIERS if g in held)

    def add(t, kind, **data):
        nonlocal last_t
        if t - last_t >= WAIT_SHOWN:
            steps.append([last_t, "wait", {"sec": t - last_t}])
        steps.append([t, kind, data])
        last_t = t

    def previous(t):
        return steps[-1] if steps and t - last_t < WAIT_SHOWN else [0, "", {}]

    def hold(step, since, t):
        if t - since >= WAIT_SHOWN:
            step[2]["hold"] = t - since

    for e in events:
        t, kind = e["t"], e["type"]
        if kind == "move":
            last_move = (t, e["x"], e["y"])
            continue
        last_move = None
        if kind == "scroll":
            pre = prefix()
            for n, ways in ((e["dy"], ("ลง", "ขึ้น")), (e["dx"], ("ซ้าย", "ขวา"))):
                if n:
                    way, prev = ways[n > 0], previous(t)
                    if prev[1] == "scroll" and (prev[2]["way"], prev[2]["pre"]) == (way, pre):
                        prev[2]["n"] += abs(n)
                    else:
                        add(t, "scroll", way=way, n=abs(n), pre=pre)
        elif kind == "click":
            x, y, button = e["x"], e["y"], e["button"]
            if e["down"]:
                pre, prev = prefix(), previous(t)
                same = (prev[1] == "click" and t - last_t < DOUBLE_CLICK and "to" not in prev[2]
                        and (prev[2]["button"], prev[2]["pre"]) == (button, pre)
                        and abs(prev[2]["x"] - x) <= DRAG_DISTANCE
                        and abs(prev[2]["y"] - y) <= DRAG_DISTANCE)
                if same:
                    prev[2]["n"] += 1
                else:
                    add(t, "click", x=x, y=y, button=button, n=1, pre=pre)
                pressed[button] = (steps[-1], t, x, y)
            elif button in pressed:
                step, t0, x0, y0 = pressed.pop(button)
                if max(abs(x0 - x), abs(y0 - y)) > DRAG_DISTANCE:
                    if step[2]["n"] > 1:   # คลิกแล้วลากต่อจากจุดเดิม เป็นสองขั้นตอน
                        step[2]["n"] -= 1
                        drag = [t0, "click", dict(step[2], n=1, x=x0, y=y0)]
                        steps.insert(steps.index(step) + 1, drag)
                        step = drag
                    step[2]["to"] = (x, y)
                    step[2]["pre"] = prefix() or step[2]["pre"]   # Ctrl ตอนปล่อย = คัดลอก
                hold(step, t0, t)
        else:
            d = e["key"]
            group = _modifier(d)
            if group:
                if e["down"]:
                    mods.setdefault(d["name"], [group, t, bool(pressed)])
                    continue
                _, t0, used = mods.pop(d["name"], (group, t, True))
                if not used and group != "shift" and group not in groups():
                    add(t0, "key", label=MODIFIERS[group], n=1)   # กดเดี่ยว ๆ เช่น ปุ่ม Win
                    hold(steps[-1], t0, t)
            else:
                ident = d.get("name") or (d["char"] if d.get("vk") is None else d["vk"])
                if e["down"]:
                    char = " " if d.get("name") == "space" else d.get("char")
                    prev = previous(t)
                    if char and char.isprintable() and not groups() - {"shift", "alt_gr"}:
                        prefix()
                        if prev[1] == "text":
                            prev[2]["text"] += char
                        else:
                            add(t, "text", text=char)
                    else:
                        label = prefix() + _key_label(d)
                        if prev[1] == "key" and prev[2]["label"] == label:
                            prev[2]["n"] += 1
                        else:
                            add(t, "key", label=label, n=1)
                        keys.setdefault(ident, (steps[-1], t))
                elif ident in keys:
                    step, t0 = keys.pop(ident)
                    if step[2]["n"] == 1:   # กดค้างจน repeat แสดงเป็นจำนวนครั้งแล้ว
                        hold(step, t0, t)
        last_t = t
    for group, t0, used in mods.values():   # กดแล้วหยุดอัดก่อนปล่อย ตอนเล่นก็ยังกดจริง
        if not used and group != "shift":
            add(max(t0, last_t), "key", label=MODIFIERS[group], n=1)
    if last_move:
        add(max(last_move[0], last_t), "move", x=last_move[1], y=last_move[2])
    return [(t, _step_text(kind, d) + (f" ค้าง {d['hold']:.1f} วินาที" if "hold" in d else ""))
            for t, kind, d in steps]


def _step_text(kind, d):
    if kind == "wait":
        return f"รอ {d['sec']:.1f} วินาที"
    if kind == "text":
        return f"พิมพ์ “{d['text']}”"
    if kind == "move":
        return f"เลื่อนเมาส์ไปที่ ({d['x']}, {d['y']})"
    if kind == "key":
        return f"กด {d['label']}" + (f" × {d['n']}" if d["n"] > 1 else "")
    if kind == "scroll":
        return f"{d['pre']}หมุนล้อเมาส์{d['way']} {d['n']} ครั้ง"
    button = BUTTONS.get(d["button"], d["button"])
    at = f"({d['x']}, {d['y']})"
    if "to" in d:
        return f"{d['pre']}ลากเมาส์{button} {at} → ({d['to'][0]}, {d['to'][1]})"
    if d["n"] == 2:
        return f"{d['pre']}ดับเบิลคลิก{button}ที่ {at}"
    times = f" {d['n']} ครั้ง" if d["n"] > 2 else ""
    return f"{d['pre']}คลิก{button}{times}ที่ {at}"


# ---------- recording ----------

class Recorder:
    def __init__(self):
        self.active = False
        self.ignore_rect = None    # (x1, y1, x2, y2) ของหน้าต่างโปรแกรมนี้เอง
        self._events = []

    def start(self, keys=True, moves=True):
        self._events = []
        self._keys, self._moves = keys, moves
        self._down = set()         # ปุ่มที่เห็นตอนกดลง ใช้ทิ้งการปล่อยที่ไม่มีคู่
        self._last_move = 0.0
        self._t0 = time.perf_counter()
        self.active = True

    def stop(self):
        self.active = False
        # เมาส์กับคีย์บอร์ดมาคนละ thread จึงเรียงตามเวลาอีกรอบ
        return sorted(self._events, key=lambda e: e["t"])

    def _add(self, kind, **data):
        self._events.append({"t": round(time.perf_counter() - self._t0, 4), "type": kind, **data})

    def _own_window(self, x, y):
        r = self.ignore_rect
        return r is not None and r[0] <= x < r[2] and r[1] <= y < r[3]

    def on_move(self, x, y):
        now = time.perf_counter()
        if not self.active or not self._moves or now - self._last_move < MOVE_INTERVAL:
            return
        if self._own_window(x, y):
            return
        self._last_move = now
        self._add("move", x=int(x), y=int(y))

    def on_click(self, x, y, button, down):
        if self.active and self._paired(button, down, down and self._own_window(x, y)):
            self._add("click", x=int(x), y=int(y), button=button.name, down=down)

    def on_scroll(self, x, y, dx, dy):
        if self.active and (dx or dy) and not self._own_window(x, y):
            self._add("scroll", x=int(x), y=int(y), dx=int(dx), dy=int(dy))

    def on_key(self, key, down):
        if not self.active or not self._keys or key is None or key in HOTKEYS:
            return
        # ตัวอักษรตอนกดกับตอนปล่อยอาจต่างกัน (ปล่อย Shift ก่อน) แต่ vk เท่าเดิม
        ident = key_ident(key)
        if self._paired(ident, down, False):
            self._add("key", key=key_to_dict(key), down=down)

    def _paired(self, ident, down, skip):
        if down:
            if skip:
                return False
            self._down.add(ident)
            return True
        if ident in self._down:
            self._down.remove(ident)
            return True
        return False


# ---------- playback ----------

def play(events, stop, repeat=1, speed=1.0, gap=0.5, on_loop=None, kb=None, ms=None):
    """เล่นมาโคร repeat รอบ (0 = ไม่จำกัด) จนกว่า stop จะถูกตั้ง คืนจำนวนรอบที่เล่นจบ"""
    kb = kb or keyboard.Controller()
    ms = ms or mouse.Controller()
    done = 0
    while repeat == 0 or done < repeat:
        if on_loop:
            on_loop(done + 1)
        if not _play_once(events, stop, speed, kb, ms):
            break
        done += 1
        if done != repeat and stop.wait(max(gap, MIN_GAP)):
            break
    return done


def _click_count(last, e):
    """นับคลิกติดกัน (macOS ต้องบอกเองว่าเป็นดับเบิลคลิก) คืน (จำนวน, เหตุการณ์นี้)"""
    n, prev = last
    if (prev and prev["button"] == e["button"] and e["t"] - prev["t"] < DOUBLE_CLICK
            and max(abs(prev["x"] - e["x"]), abs(prev["y"] - e["y"])) <= DRAG_DISTANCE):
        return n + 1, e
    return 1, e


def _play_once(events, stop, speed, kb, ms):
    held = {}
    clicks = (0, None)
    start = time.perf_counter()
    try:
        for e in events:
            # เทียบกับเวลาเริ่มรอบเสมอ ความคลาดเคลื่อนจึงไม่สะสม
            wait = start + e["t"] / speed - time.perf_counter()
            if stop.wait(wait) if wait > 0 else stop.is_set():
                return False
            kind = e["type"]
            if kind == "key":
                key = key_from_dict(e["key"])
                device, ident = kb, ("key", key_ident(key))
            else:
                ms.position = (e["x"], e["y"])
                if kind == "move":
                    continue
                if kind == "scroll":
                    ms.scroll(e["dx"], e["dy"])
                    continue
                key = mouse.Button[e["button"]]
                device, ident = ms, ("button", key)
                if MAC and e["down"]:
                    clicks = _click_count(clicks, e)
                    ms._click = clicks[0] - 1   # pynput บวกหนึ่งให้ตอน press
            if e["down"]:
                held[ident] = (device, key)
                device.press(key)
            else:
                device.release(key)
                held.pop(ident, None)
        return True
    finally:
        # หยุดกลางคันต้องไม่ทิ้ง Ctrl/Shift/ปุ่มเมาส์ค้างไว้
        for device, key in held.values():
            device.release(key)


# ---------- global hooks ----------

class Hooks:
    """ฟังเมาส์/คีย์บอร์ดทั้งเครื่อง ส่งให้ recorder และเรียก on_hotkey เมื่อกด F8/F9"""

    def __init__(self, recorder, on_hotkey):
        self.recorder = recorder
        self.on_hotkey = on_hotkey
        self._held = set()   # กัน auto-repeat ตอนกดปุ่มลัดค้าง
        self.kb = KeyListener(
            on_press=lambda k: self._key(k, True), on_release=lambda k: self._key(k, False),
            win32_event_filter=self._win32_filter, darwin_intercept=self._mac_intercept)
        self.ms = MouseListener(
            on_move=lambda x, y: recorder.on_move(x, y),
            on_click=lambda x, y, b, d: recorder.on_click(x, y, b, d),
            on_scroll=lambda x, y, dx, dy: recorder.on_scroll(x, y, dx, dy))

    def start(self):
        for listener in (self.kb, self.ms):
            listener.start()
            listener.wait()

    def stop(self):
        self.kb.stop()
        self.ms.stop()

    def _hotkey(self, action, down):
        if not down:
            self._held.discard(action)
        elif action not in self._held:
            self._held.add(action)
            self.on_hotkey(action)

    def _win32_filter(self, msg, data):
        action = HOTKEY_VKS.get(data.vkCode)
        if action:
            self._hotkey(action, msg in (0x0100, 0x0104))   # WM_KEYDOWN, WM_SYSKEYDOWN
            self.kb.suppress_event()   # ไม่ให้ถึงโปรแกรมอื่น (F8/F9 มีความหมายใน Excel)
        return True

    @staticmethod
    def _mac_intercept(event_type, event):
        """กลืน F8/F9 (_key ได้รับไปแล้ว) ไม่ให้ถึงโปรแกรมอื่น"""
        if event_type in (Quartz.kCGEventKeyDown, Quartz.kCGEventKeyUp):
            vk = Quartz.CGEventGetIntegerValueField(event, Quartz.kCGKeyboardEventKeycode)
            if vk in MAC_HOTKEY_VKS:
                return None
        return event

    def _key(self, key, down):
        if key in HOTKEYS:   # Windows จัดการใน _win32_filter แล้ว ไม่มาถึงตรงนี้
            self._hotkey(HOTKEYS[key], down)
        else:
            self.recorder.on_key(key, down)


# ---------- window ----------

class App:
    def __init__(self, history_dir=None):
        import tkinter as tk
        from tkinter import filedialog, messagebox, simpledialog, ttk
        self.tk, self.filedialog, self.messagebox, self.simpledialog = (
            tk, filedialog, messagebox, simpledialog)
        self.events, self.screen, self.name = [], (), ""
        self.history = History(history_dir or default_history_dir())
        self.current = None    # id ในประวัติของมาโครที่เลือกอยู่
        self.image = None      # ภาพหน้าจอตอนเริ่มอัด
        self.in_dialog = False
        self.recorder = Recorder()
        self.stop_play = threading.Event()
        self.playing = False
        self.inbox = queue.Queue()   # thread อื่นห้ามแตะ tkinter ตรง ๆ

        root = self.root = tk.Tk()
        root.title("Macro Recorder")
        root.resizable(False, False)
        root.attributes("-topmost", True)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("<Configure>", lambda e: self._update_rect())
        f = ttk.Frame(root, padding=12)
        f.grid()

        self.b_rec = ttk.Button(f, text=f"● อัด ({REC_KEY})", command=self.toggle_record, takefocus=False)
        self.b_play = ttk.Button(f, text=f"▶ เล่น ({PLAY_KEY})", command=self.toggle_play, takefocus=False)
        self.b_open = ttk.Button(f, text="เปิด…", command=self.open, takefocus=False)
        self.b_save = ttk.Button(f, text="บันทึก…", command=self.save, takefocus=False)
        for i, b in enumerate((self.b_rec, self.b_play, self.b_open, self.b_save)):
            b.grid(row=0, column=i, padx=2)

        self.v_repeat = tk.StringVar(value="1")
        self.v_gap = tk.StringVar(value="0.5")
        self.v_speed = tk.StringVar(value="1")
        rows = (("จำนวนรอบ (0 = ไม่จำกัด)", self.v_repeat, 0, 999999, 1),
                ("พักระหว่างรอบ (วินาที)", self.v_gap, 0, 86400, 0.5),
                ("ความเร็ว (เท่า)", self.v_speed, 0.1, 20, 0.5))
        for i, (label, var, lo, hi, step) in enumerate(rows, 1):
            ttk.Label(f, text=label).grid(row=i, column=0, columnspan=2, sticky="w", pady=2)
            ttk.Spinbox(f, textvariable=var, from_=lo, to=hi, increment=step, width=10).grid(
                row=i, column=2, columnspan=2, sticky="e")

        self.v_keys = tk.BooleanVar(value=True)
        self.v_moves = tk.BooleanVar(value=True)
        ttk.Checkbutton(f, text="อัดคีย์บอร์ด (อย่าพิมพ์รหัสผ่านระหว่างอัด)", variable=self.v_keys,
                        takefocus=False).grid(row=4, column=0, columnspan=4, sticky="w")
        ttk.Checkbutton(f, text="อัดเส้นทางเมาส์", variable=self.v_moves,
                        takefocus=False).grid(row=5, column=0, columnspan=4, sticky="w")
        self.v_status = tk.StringVar(value=f"พร้อม กด {REC_KEY} เพื่อเริ่มอัด")
        ttk.Label(f, textvariable=self.v_status, wraplength=340).grid(
            row=6, column=0, columnspan=4, sticky="w", pady=(8, 0))

        h = self.f_history = ttk.LabelFrame(f, text="ประวัติมาโคร (คลิกเพื่อเลือก, ดับเบิลคลิกเพื่อเล่น)",
                                            padding=6)
        h.grid(row=7, column=0, columnspan=4, sticky="ew", pady=(10, 0))
        h.columnconfigure(0, weight=1)
        ttk.Style(root).configure("History.Treeview", rowheight=THUMB_SIZE[1] + 6)
        self.tree = ttk.Treeview(h, style="History.Treeview", columns=("info",), show="tree",
                                 height=4, selectmode="browse", takefocus=False)
        self.tree.column("#0", width=330)
        self.tree.column("info", width=90, anchor="e", stretch=False)
        self.tree.grid(row=0, column=0, columnspan=2, sticky="ew")
        bar = ttk.Scrollbar(h, command=self.tree.yview)
        bar.grid(row=0, column=2, sticky="ns")
        self.tree.config(yscrollcommand=bar.set)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._select())
        self.tree.bind("<Double-1>", lambda e: self._play_row(e.y))
        self.b_rename = ttk.Button(h, text="เปลี่ยนชื่อ…", command=self.rename, takefocus=False)
        self.b_delete = ttk.Button(h, text="ลบ…", command=self.delete, takefocus=False)
        self.b_rename.grid(row=1, column=0, sticky="e", pady=(6, 0), padx=2)
        self.b_delete.grid(row=1, column=1, sticky="e", pady=(6, 0))
        p = self.f_steps = ttk.LabelFrame(f, text="ขั้นตอนของมาโครที่เลือก (ยังไม่รัน)", padding=6)
        p.grid(row=7, column=4, sticky="nsew", pady=(10, 0), padx=(10, 0))
        p.rowconfigure(0, weight=1)
        self.steps = tk.Listbox(p, width=44, height=8, activestyle="none", takefocus=False)
        self.steps.grid(row=0, column=0, sticky="nsew")
        ybar = ttk.Scrollbar(p, command=self.steps.yview)
        ybar.grid(row=0, column=1, sticky="ns")
        xbar = ttk.Scrollbar(p, orient="horizontal", command=self.steps.xview)
        xbar.grid(row=1, column=0, sticky="ew")
        self.steps.config(yscrollcommand=ybar.set, xscrollcommand=xbar.set)
        self.refresh()

        self.hooks = Hooks(self.recorder, self._hotkey)
        if MAC:
            root.createcommand("::tk::mac::Quit", self.close)
            self._ask_permissions()
        self.hooks.start()
        self._poll()

    def _ask_permissions(self):
        """macOS ถามผู้ใช้ให้เองครั้งแรก หลังอนุญาตต้องเปิดแอปใหม่"""
        trusted = HIServices.AXIsProcessTrustedWithOptions(
            {HIServices.kAXTrustedCheckOptionPrompt: True})
        if not Quartz.CGPreflightListenEventAccess():
            trusted = Quartz.CGRequestListenEventAccess() and trusted
        if not Quartz.CGPreflightScreenCaptureAccess():
            Quartz.CGRequestScreenCaptureAccess()   # ใช้แค่ทำภาพในประวัติ
        if not trusted:
            self.v_status.set("⚠ ยังอัด/เล่นไม่ได้: เปิด System Settings → Privacy & Security "
                              "แล้วอนุญาต Macro Recorder ใน Accessibility และ Input Monitoring "
                              "จากนั้นปิดแล้วเปิดแอปใหม่")

    def _step_aside(self):
        """หลบไม่ให้บังจุดที่มาโครจะคลิก และคืนโฟกัสให้โปรแกรมเดิม"""
        if MAC:
            NSApplication.sharedApplication().hide_(None)   # ย่อเฉย ๆ บน Mac โฟกัสไม่กลับ
        else:
            self.root.iconify()

    def _come_back(self):
        if MAC:
            NSApplication.sharedApplication().unhideWithoutActivation()
        else:
            self.root.deiconify()

    # --- called from hook / player threads ---

    def _hotkey(self, action):
        if self.playing:
            self.stop_play.set()   # หยุดทันที ไม่รอคิวของหน้าต่าง
        else:
            self.inbox.put((action,))

    # --- main thread ---

    def _poll(self):
        while True:
            try:
                msg, *args = self.inbox.get_nowait()
            except queue.Empty:
                break
            if self.in_dialog and msg in ("record", "play"):
                continue
            if msg == "record":
                self.toggle_record()
            elif msg == "play":
                self.toggle_play()
            elif msg == "loop":
                self.v_status.set(f"กำลังเล่นรอบที่ {args[0]} ({PLAY_KEY} = หยุด)")
            elif msg == "done":
                self._play_done(*args)
        self._timer = self.root.after(30, self._poll)

    @contextlib.contextmanager
    def _dialog(self):
        """ระหว่างกล่องโต้ตอบเปิดอยู่ F8/F9 ต้องไม่ทำงาน"""
        self.in_dialog = True
        try:
            yield
        finally:
            self.in_dialog = False

    def _error(self, title, err):
        with self._dialog():
            self.messagebox.showerror(title, str(err), parent=self.root)

    def _update_rect(self):
        r = self.root
        x, y = r.winfo_rootx(), r.winfo_rooty()
        # เผื่อขอบและแถบหัวหน้าต่าง
        self.recorder.ignore_rect = (r.winfo_x(), r.winfo_y(),
                                     x + r.winfo_width() + 8, y + r.winfo_height() + 8)

    def _screen(self):
        return self.root.winfo_screenwidth(), self.root.winfo_screenheight()

    def _buttons(self, **enabled):
        for name in ("rec", "play", "open", "save", "rename", "delete"):
            getattr(self, f"b_{name}").state(["!disabled" if enabled.get(name, True) else "disabled"])

    # --- history ---

    def refresh(self, select=None):
        self.tree.delete(*self.tree.get_children())
        self.thumbs = {}   # tkinter ไม่ถือ reference ของภาพให้
        broken = 0
        for ident in self.history.ids():
            try:
                events, _, name = load_macro(self.history.path(ident))
            except (OSError, ValueError):
                broken += 1
                continue
            try:
                self.thumbs[ident] = self.tk.PhotoImage(master=self.root,
                                                        file=self.history.path(ident, ".png"))
            except self.tk.TclError:
                self.thumbs[ident] = self.tk.PhotoImage(master=self.root, width=THUMB_SIZE[0],
                                                        height=THUMB_SIZE[1])
            self.tree.insert("", "end", iid=ident, text="  " + (name or ident),
                             image=self.thumbs[ident], values=(f"{events[-1]['t']:.1f} วินาที",))
        if broken:
            self.v_status.set(f"ข้ามไฟล์ประวัติที่อ่านไม่ได้ {broken} ไฟล์")
        if select and self.tree.exists(select):
            self.tree.selection_set(select)
            self.tree.see(select)

    def _select(self):
        chosen = self.tree.selection()
        if not chosen or chosen[0] == self.current or self.playing or self.recorder.active:
            return
        try:
            events, screen, name = load_macro(self.history.path(chosen[0]))
        except (OSError, ValueError) as err:
            self.events, self.current = [], None   # ห้ามเล่นตัวเก่าแทนตัวที่เลือก
            self._show_steps()
            self.v_status.set(f"เปิดไม่ได้: {err}")
            return
        self.events, self.screen, self.name, self.current = events, screen, name, chosen[0]
        self._show_steps()
        note = ""
        if screen and screen != self._screen():
            note = f" ⚠ อัดบนจอ {screen[0]}×{screen[1]} ซึ่งไม่ตรงกับจอนี้ ตำแหน่งคลิกอาจเพี้ยน"
        self.v_status.set(f"เลือก {name}: {len(events)} เหตุการณ์ กด {PLAY_KEY} เพื่อเล่น{note}")

    def _play_row(self, y):
        if self.tree.identify_row(y):
            self._select()   # เหตุการณ์เลือกอาจยังไม่ถูกประมวลผล อย่าเล่นตัวเก่า
            self.toggle_play()

    def _show_steps(self):
        self.steps.delete(0, "end")
        for i, (t, text) in enumerate(describe(self.events), 1):
            self.steps.insert("end", f"{i}. [{t:.1f} วิ] {text}")

    def _add(self, events, screen, name="", image=None):
        """เก็บเข้าประวัติแล้วเลือกให้เลย"""
        self.events, self.screen, self.name, self.current = events, screen, name, None
        try:
            ident = self.history.add(events, screen, name, image)
        except OSError as err:
            self.tree.selection_set()
            self._show_steps()
            self.v_status.set(f"เก็บเข้าประวัติไม่ได้ ({err}) แต่ยังกด {PLAY_KEY} เล่นได้")
            return
        self.refresh(ident)
        self._select()

    def rename(self):
        ident = self.current
        if not ident:
            self.v_status.set("เลือกมาโครในประวัติก่อน")
            return
        with self._dialog():
            name = self.simpledialog.askstring("เปลี่ยนชื่อ", "ชื่อใหม่", parent=self.root,
                                               initialvalue=self.name)
        if not name or not name.strip():
            return
        try:
            self.history.rename(ident, name.strip())
        except (OSError, ValueError) as err:
            self._error("เปลี่ยนชื่อไม่ได้", err)
            self.refresh(ident)
            if not self.tree.exists(ident):   # ไฟล์หายไปแล้ว
                self.events, self.current = [], None
                self._show_steps()
            return
        self.current = None    # ให้โหลดใหม่พร้อมชื่อใหม่
        self.refresh(ident)

    def delete(self):
        ident = self.current
        if not ident:
            self.v_status.set("เลือกมาโครในประวัติก่อน")
            return
        with self._dialog():
            sure = self.messagebox.askyesno("ลบมาโคร", f"ลบ {self.name} ถาวรไหม?", parent=self.root)
        if not sure:
            return
        try:
            self.history.delete(ident)
        except OSError as err:
            self._error("ลบไม่ได้", err)
            return
        if self.current == ident:
            self.events, self.current = [], None
            self._show_steps()
        self.refresh(self.current)
        self.v_status.set("ลบแล้ว")

    # --- record / play ---

    def toggle_record(self):
        if self.playing:
            return
        if self.recorder.active:
            events = self.recorder.stop()
            self.b_rec.config(text=f"● อัด ({REC_KEY})")
            self._buttons()
            self.f_history.grid()
            self.f_steps.grid()
            self.tree.config(selectmode="browse")
            if events:
                self._add(events, self._screen(), image=self.image)
            else:
                self.v_status.set("ไม่มีอะไรถูกอัด")
            self.image = None
            return
        self.f_steps.grid_remove()
        self.f_history.grid_remove()   # ย่อหน้าต่างให้บังจอน้อยลงระหว่างอัด
        self.tree.config(selectmode="none")
        self.root.update_idletasks()
        self._update_rect()
        self.image = grab_screen()
        self.b_rec.config(text=f"■ หยุด ({REC_KEY})")
        self._buttons(play=False, open=False, save=False)
        self.v_status.set(f"กำลังอัด… กด {REC_KEY} เพื่อหยุด")
        self.recorder.start(keys=self.v_keys.get(), moves=self.v_moves.get())

    def toggle_play(self):
        if self.playing or self.recorder.active:
            return
        if not self.events:
            self.v_status.set(f"ยังไม่มีมาโคร กด {REC_KEY} เพื่ออัด หรือเปิดไฟล์")
            return
        try:
            repeat = int(self.v_repeat.get())
            gap, speed = float(self.v_gap.get()), float(self.v_speed.get())
            if repeat < 0 or not 0 <= gap <= 86400 or not 0.1 <= speed <= 20:
                raise ValueError
        except ValueError:
            self.v_status.set("ค่าไม่ถูกต้อง: รอบ ≥ 0, พัก 0–86400 วินาที, ความเร็ว 0.1–20 เท่า")
            return
        self.stop_play.clear()
        self.playing = True
        self.tree.config(selectmode="none")
        self._buttons(rec=False, play=False, open=False, save=False)
        self._step_aside()
        kb = keyboard.Controller()   # macOS ให้อ่านผังแป้นจาก main thread เท่านั้น
        threading.Thread(target=self._play_thread, args=(self.events, repeat, speed, gap, kb),
                         daemon=True).start()

    def _play_thread(self, events, repeat, speed, gap, kb):
        done, error = 0, None
        try:
            if not self.stop_play.wait(0.5):   # รอหน้าต่างย่อและโปรแกรมเดิมกลับมา active
                done = play(events, self.stop_play, repeat, speed, gap,
                            on_loop=lambda n: self.inbox.put(("loop", n)), kb=kb)
        except Exception as err:   # แสดงให้ผู้ใช้เห็น ไม่งั้น pythonw เงียบหายไป
            error = err
        self.inbox.put(("done", done, error))

    def _play_done(self, done, error):
        self.playing = False
        self.tree.config(selectmode="browse")
        self._buttons()
        self._come_back()
        if error:
            self.v_status.set(f"เล่นไม่สำเร็จ: {error}")
        else:
            self.v_status.set(f"{'หยุดแล้ว' if self.stop_play.is_set() else 'เสร็จ'} เล่นครบ {done} รอบ")

    # --- files ---

    def open(self):
        """นำไฟล์เข้าประวัติ"""
        with self._dialog():
            path = self.filedialog.askopenfilename(parent=self.root,
                                                   filetypes=[("Macro", "*.json")])
        if not path:
            return
        try:
            events, screen, name = load_macro(path)
        except (OSError, ValueError) as err:
            self._error("เปิดไม่ได้", err)
            return
        self._add(events, screen, name or os.path.splitext(os.path.basename(path))[0])

    def save(self):
        """ส่งออกมาโครที่เลือกเป็นไฟล์"""
        if not self.events:
            self.v_status.set("ยังไม่มีมาโครให้บันทึก")
            return
        events, screen, name = self.events, self.screen, self.name
        with self._dialog():
            path = self.filedialog.asksaveasfilename(
                parent=self.root, defaultextension=".json", filetypes=[("Macro", "*.json")],
                initialfile="macro.json")
        if not path:
            return
        try:
            save_macro(path, events, screen, name)
        except OSError as err:
            self._error("บันทึกไม่ได้", err)
            return
        self.v_status.set("บันทึกแล้ว")

    def close(self):
        self.stop_play.set()
        self.hooks.stop()
        self.root.after_cancel(self._timer)
        self.root.destroy()


if __name__ == "__main__":
    App().root.mainloop()
