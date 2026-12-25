"""python -m unittest  (ต้องมีจอ: Windows desktop หรือ Xvfb)  ส่งเมาส์/คีย์จริงเข้าเครื่องที่รัน"""
import os
import sys
import tempfile
import threading
import time
import unittest

from pynput import keyboard, mouse

import macro_recorder as mr

Key, Button = keyboard.Key, mouse.Button
# บน Windows ใช้ virtual key เหมือนแป้นจริง ส่ง "a" ตรง ๆ จะกลายเป็น Unicode packet
A_KEY = keyboard.KeyCode.from_vk(0x41) if sys.platform == "win32" else "a"


def is_a(k):
    return getattr(k, "vk", None) == 0x41 or getattr(k, "char", None) in ("a", "A")


class Fake:
    def __init__(self):
        self.log, self.position = [], None

    def press(self, k): self.log.append(("press", k))
    def release(self, k): self.log.append(("release", k))
    def scroll(self, dx, dy): self.log.append(("scroll", dx, dy))


def key(t, name, down):
    return {"t": t, "type": "key", "key": {"name": name}, "down": down}


def until(cond, timeout=5):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.01)
    return False


class Logic(unittest.TestCase):
    def test_repeat_count(self):
        kb = Fake()
        n = mr.play([key(0, "enter", True), key(0, "enter", False)], threading.Event(), 3, gap=0, kb=kb, ms=Fake())
        self.assertEqual((n, len(kb.log)), (3, 6))

    def test_speed(self):
        t = time.perf_counter()
        mr.play([key(1, "enter", True)], threading.Event(), speed=10, kb=Fake(), ms=Fake())
        self.assertTrue(0.09 < time.perf_counter() - t < 0.5)

    def test_stop_infinite_releases_held_keys(self):
        kb, stop = Fake(), threading.Event()
        threading.Timer(0.1, stop.set).start()
        t = time.perf_counter()
        n = mr.play([key(0, "ctrl_l", True), key(60, "ctrl_l", False)], stop, 0, kb=kb, ms=Fake())
        self.assertEqual(n, 0)
        self.assertLess(time.perf_counter() - t, 1)
        self.assertEqual(kb.log, [("press", Key.ctrl_l), ("release", Key.ctrl_l)])

    def test_recorder_filters(self):
        r = mr.Recorder()
        r.ignore_rect = (0, 0, 100, 100)
        r.start()
        r.on_click(50, 50, Button.left, True)      # own window
        r.on_click(50, 50, Button.left, False)
        r.on_key(Key.shift, False)                 # release without press
        r.on_key(Key.f8, True)                     # hotkey
        r.on_key(None, True)
        r.on_key(keyboard.KeyCode(vk=65, char="A"), True)
        r.on_key(keyboard.KeyCode(vk=65, char="a"), False)
        r.on_click(200, 200, Button.left, True)
        r.on_click(50, 50, Button.left, False)     # drag ending over own window
        self.assertEqual([(e["type"], e["down"]) for e in r.stop()],
                         [("key", True), ("key", False), ("click", True), ("click", False)])

    def test_keyboard_opt_out(self):
        r = mr.Recorder()
        r.start(keys=False)
        r.on_key(keyboard.KeyCode.from_char("x"), True)
        self.assertEqual(r.stop(), [])

    def test_file_roundtrip_and_validation(self):
        events = [key(0, "enter", True), {"t": 1, "type": "key", "key": {"vk": 65, "char": "ฟ"}, "down": True}]
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "m.json")
            mr.save_macro(p, events, (1920, 1080))
            self.assertEqual(mr.load_macro(p), (events, (1920, 1080)))
        for bad in ([], [{"t": 0, "type": "nope"}], [key(1, "enter", True), key(0, "enter", False)],
                    [key(0, "no_such_key", True)], [key(float("nan"), "enter", True)], [5]):
            with self.assertRaises(ValueError):
                mr.validate_events(bad)


class EndToEnd(unittest.TestCase):
    """โปรแกรมจริง + hook จริง: กด F8, ทำงาน, F8, F9 แล้วดูว่าระบบได้รับสิ่งเดิม"""

    def test_record_then_play(self):
        app = mr.App()
        self.addCleanup(app.root.destroy)
        self.addCleanup(app.hooks.stop)
        app.root.geometry("+0+0")
        kb, ms, errors = keyboard.Controller(), mouse.Controller(), []
        seen, todo = [], []

        def tap(k):
            kb.press(k); time.sleep(0.03); kb.release(k); time.sleep(0.03)

        def scenario():
            try:
                time.sleep(0.5)
                tap(Key.f8)
                assert until(lambda: app.recorder.active), "F8 did not start recording"
                time.sleep(0.1)
                ms.position = (500, 400); time.sleep(0.05)
                ms.press(Button.left); time.sleep(0.03); ms.release(Button.left)
                ms.scroll(0, -1); time.sleep(0.05)
                kb.press(Key.shift); tap(A_KEY); kb.release(Key.shift); time.sleep(0.1)
                tap(Key.f8)
                assert until(lambda: app.events and not app.recorder.active), "F8 did not stop"
                kinds = [e["type"] for e in app.events]
                assert kinds.count("click") == 2 and "scroll" in kinds, app.events
                # X11 อาจรายงาน Shift ซ้ำ จึงนับแบบไม่ซ้ำ
                keys = {(e["key"].get("vk") or e["key"].get("char") or e["key"].get("name"), e["down"]) for e in app.events if e["type"] == "key"}
                assert len(keys) == 4, app.events
                click = next(e for e in app.events if e["type"] == "click")
                assert (click["x"], click["y"]) == (500, 400), click

                ms.position = (600, 300); time.sleep(0.1)
                # ฟังด้วย listener แยก ไม่ใช้ของโปรแกรม
                kl = keyboard.Listener(on_press=lambda k: seen.append(("key", k)))
                ml = mouse.Listener(on_click=lambda x, y, b, d: seen.append(("click", x, y, d)),
                                    on_scroll=lambda x, y, dx, dy: seen.append(("scroll", dy)))
                kl.start(); ml.start(); kl.wait(); ml.wait()
                set_repeat(2)
                tap(Key.f9)
                assert until(lambda: app.playing), "F9 did not start"
                assert until(lambda: not app.playing, 10), "playback did not finish"
                time.sleep(0.2)
                assert seen.count(("click", 500, 400, True)) == 2, seen
                assert seen.count(("scroll", -1)) == 2, seen
                assert sum(e[0] == "key" and is_a(e[1]) for e in seen) == 2, seen

                set_repeat(0)          # ไม่จำกัดรอบ แล้วหยุดด้วย F9
                tap(Key.f9)
                assert until(lambda: app.playing), "F9 did not start again"
                time.sleep(0.7)
                tap(Key.f9)
                assert until(lambda: not app.playing, 2), "F9 did not stop playback"
                kl.stop(); ml.stop()
            except BaseException as err:
                errors.append(err)
            finally:
                finished.set()

        def set_repeat(n):
            todo.append(n)   # tkinter ใช้ได้จาก main thread เท่านั้น
            time.sleep(0.2)
        finished = threading.Event()
        threading.Thread(target=scenario, daemon=True).start()
        while not finished.is_set():
            if todo:
                app.v_repeat.set(str(todo.pop()))
            app.root.update()
            time.sleep(0.005)
        if errors:
            raise errors[0]


if __name__ == "__main__":
    unittest.main()
