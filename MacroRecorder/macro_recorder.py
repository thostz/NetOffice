"""Macro Recorder: อัดเมาส์/คีย์บอร์ดแล้วเล่นซ้ำ (Windows)

F8 = เริ่ม/หยุดอัด, F9 = เริ่ม/หยุดเล่น  (ระหว่างเล่น กดปุ่มไหนก็หยุดทันที)
"""
import json
import os
import queue
import sys
import threading
import time

if sys.platform == "win32":
    # ต้องตั้งก่อนสร้างหน้าต่างหรือ hook ไม่งั้นพิกัดเพี้ยนบนจอที่ตั้ง scale 125%/150%
    import ctypes
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except (AttributeError, OSError):
        pass

from pynput import keyboard, mouse

FORMAT_VERSION = 1
MOVE_INTERVAL = 0.01   # เก็บตำแหน่งเมาส์ไม่ถี่กว่านี้ (วินาที)
MIN_GAP = 0.05         # เว้นระหว่างรอบอย่างน้อยเท่านี้ กันวนรัวจนเครื่องค้าง
HOTKEYS = {keyboard.Key.f8: "record", keyboard.Key.f9: "play"}
HOTKEY_VKS = {0x77: "record", 0x78: "play"}


# ---------- macro data ----------

def key_to_dict(key):
    if isinstance(key, keyboard.Key):
        return {"name": key.name}
    return {"vk": key.vk, "char": key.char}


def key_from_dict(d):
    if "name" in d:
        return keyboard.Key[d["name"]]
    if d.get("vk") is not None:
        # ใช้ vk ก่อน char เพื่อให้ Ctrl+C ฯลฯ และแป้นไทยเล่นกลับเป็นปุ่มเดิม
        return keyboard.KeyCode(vk=int(d["vk"]), char=d.get("char"))
    if not isinstance(d.get("char"), str) or len(d["char"]) != 1:
        raise ValueError("ปุ่มไม่ถูกต้อง")
    return keyboard.KeyCode.from_char(d["char"])


def validate_events(events):
    """ตรวจทั้งไฟล์ก่อนเล่น จะได้ไม่พังกลางทาง"""
    if not isinstance(events, list) or not events:
        raise ValueError("ไม่มีเหตุการณ์ในมาโคร")
    last = 0.0
    for i, e in enumerate(events, 1):
        try:
            t = float(e["t"])
            if not last <= t < float("inf"):
                raise ValueError("เวลาไม่เรียงลำดับ")
            last = t
            kind = e["type"]
            if kind == "key":
                key_from_dict(e["key"])
                bool(e["down"])
            elif kind in ("move", "click", "scroll"):
                int(e["x"]), int(e["y"])
                if kind == "click":
                    mouse.Button[e["button"]]
                    bool(e["down"])
                elif kind == "scroll":
                    int(e["dx"]), int(e["dy"])
            else:
                raise ValueError(f"ไม่รู้จักชนิด {kind!r}")
        except (KeyError, TypeError, ValueError, AttributeError) as err:
            raise ValueError(f"เหตุการณ์ที่ {i} ไม่ถูกต้อง: {err}") from err
    return events


def save_macro(path, events, screen):
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"version": FORMAT_VERSION, "screen": list(screen), "events": events},
                  f, ensure_ascii=False, indent=1)


def load_macro(path):
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict) or data.get("version") != FORMAT_VERSION:
        raise ValueError("ไม่ใช่ไฟล์มาโครของโปรแกรมนี้")
    return validate_events(data.get("events")), tuple(data.get("screen") or ())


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
        ident = getattr(key, "vk", None) or key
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


def _play_once(events, stop, speed, kb, ms):
    held = {}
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
                device, ident = kb, ("key", getattr(key, "vk", None) or key)
            else:
                ms.position = (e["x"], e["y"])
                if kind == "move":
                    continue
                if kind == "scroll":
                    ms.scroll(e["dx"], e["dy"])
                    continue
                key = mouse.Button[e["button"]]
                device, ident = ms, ("button", key)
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
        self.kb = keyboard.Listener(
            on_press=lambda k: self._key(k, True), on_release=lambda k: self._key(k, False),
            win32_event_filter=self._win32_filter)
        self.ms = mouse.Listener(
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

    def _key(self, key, down):
        if key in HOTKEYS:   # Windows จัดการใน _win32_filter แล้ว ไม่มาถึงตรงนี้
            self._hotkey(HOTKEYS[key], down)
        else:
            self.recorder.on_key(key, down)


# ---------- window ----------

class App:
    def __init__(self):
        import tkinter as tk
        from tkinter import filedialog, messagebox, ttk
        self.filedialog, self.messagebox = filedialog, messagebox
        self.events, self.path = [], None
        self.saved = True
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

        self.b_rec = ttk.Button(f, text="● อัด (F8)", command=self.toggle_record, takefocus=False)
        self.b_play = ttk.Button(f, text="▶ เล่น (F9)", command=self.toggle_play, takefocus=False)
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
        self.v_status = tk.StringVar(value="พร้อม กด F8 เพื่อเริ่มอัด")
        ttk.Label(f, textvariable=self.v_status, wraplength=340).grid(
            row=6, column=0, columnspan=4, sticky="w", pady=(8, 0))

        self.hooks = Hooks(self.recorder, self._hotkey)
        self.hooks.start()
        self._poll()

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
            if msg == "record":
                self.toggle_record()
            elif msg == "play":
                self.toggle_play()
            elif msg == "loop":
                self.v_status.set(f"กำลังเล่นรอบที่ {args[0]} (F9 = หยุด)")
            elif msg == "done":
                self._play_done(*args)
        self.root.after(30, self._poll)

    def _update_rect(self):
        r = self.root
        x, y = r.winfo_rootx(), r.winfo_rooty()
        # เผื่อขอบและแถบหัวหน้าต่าง
        self.recorder.ignore_rect = (r.winfo_x(), r.winfo_y(),
                                     x + r.winfo_width() + 8, y + r.winfo_height() + 8)

    def _screen(self):
        return self.root.winfo_screenwidth(), self.root.winfo_screenheight()

    def _buttons(self, **enabled):
        for name in ("rec", "play", "open", "save"):
            getattr(self, f"b_{name}").state(["!disabled" if enabled.get(name, True) else "disabled"])

    def _may_discard(self):
        return self.saved or self.messagebox.askyesno(
            "Macro Recorder", "มาโครปัจจุบันยังไม่ได้บันทึก ทิ้งเลยไหม?", parent=self.root)

    def toggle_record(self):
        if self.playing:
            return
        if self.recorder.active:
            self.events = self.recorder.stop()
            self.saved, self.path = not self.events, None
            self.b_rec.config(text="● อัด (F8)")
            self._buttons()
            if self.events:
                self.v_status.set(f"อัดได้ {len(self.events)} เหตุการณ์ "
                                  f"ยาว {self.events[-1]['t']:.1f} วินาที กด F9 เพื่อเล่น")
            else:
                self.v_status.set("ไม่มีอะไรถูกอัด")
            return
        if not self._may_discard():
            return
        self._update_rect()
        self.b_rec.config(text="■ หยุด (F8)")
        self._buttons(play=False, open=False, save=False)
        self.v_status.set("กำลังอัด… กด F8 เพื่อหยุด")
        self.recorder.start(keys=self.v_keys.get(), moves=self.v_moves.get())

    def toggle_play(self):
        if self.playing or self.recorder.active:
            return
        if not self.events:
            self.v_status.set("ยังไม่มีมาโคร กด F8 เพื่ออัด หรือเปิดไฟล์")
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
        self._buttons(rec=False, play=False, open=False, save=False)
        self.root.iconify()   # หลบไม่ให้บังจุดที่มาโครจะคลิก
        threading.Thread(target=self._play_thread, args=(self.events, repeat, speed, gap),
                         daemon=True).start()

    def _play_thread(self, events, repeat, speed, gap):
        done, error = 0, None
        try:
            if not self.stop_play.wait(0.5):   # รอหน้าต่างย่อและโปรแกรมเดิมกลับมา active
                done = play(events, self.stop_play, repeat, speed, gap,
                            on_loop=lambda n: self.inbox.put(("loop", n)))
        except Exception as err:   # แสดงให้ผู้ใช้เห็น ไม่งั้น pythonw เงียบหายไป
            error = err
        self.inbox.put(("done", done, error))

    def _play_done(self, done, error):
        self.playing = False
        self._buttons()
        self.root.deiconify()
        if error:
            self.v_status.set(f"เล่นไม่สำเร็จ: {error}")
        else:
            self.v_status.set(f"{'หยุดแล้ว' if self.stop_play.is_set() else 'เสร็จ'} เล่นครบ {done} รอบ")

    def open(self):
        if not self._may_discard():
            return
        path = self.filedialog.askopenfilename(parent=self.root, filetypes=[("Macro", "*.json")])
        if not path:
            return
        try:
            events, screen = load_macro(path)
        except (OSError, ValueError) as err:
            self.messagebox.showerror("เปิดไม่ได้", str(err), parent=self.root)
            return
        self.events, self.path, self.saved = events, path, True
        note = ""
        if screen and screen != self._screen():
            note = f" ⚠ อัดบนจอ {screen[0]}×{screen[1]} ซึ่งไม่ตรงกับจอนี้ ตำแหน่งคลิกอาจเพี้ยน"
        self.v_status.set(f"เปิดแล้ว {len(events)} เหตุการณ์{note}")

    def save(self):
        if not self.events:
            self.v_status.set("ยังไม่มีมาโครให้บันทึก")
            return
        path = self.filedialog.asksaveasfilename(
            parent=self.root, defaultextension=".json", filetypes=[("Macro", "*.json")],
            initialfile=os.path.basename(self.path or "macro.json"))
        if not path:
            return
        try:
            save_macro(path, self.events, self._screen())
        except OSError as err:
            self.messagebox.showerror("บันทึกไม่ได้", str(err), parent=self.root)
            return
        self.path, self.saved = path, True
        self.v_status.set("บันทึกแล้ว")

    def close(self):
        if not self.recorder.active and not self._may_discard():
            return
        self.stop_play.set()
        self.hooks.stop()
        self.root.destroy()


if __name__ == "__main__":
    App().root.mainloop()
