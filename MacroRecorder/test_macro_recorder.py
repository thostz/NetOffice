"""python -m unittest  (ต้องมีจอ: Windows desktop หรือ Xvfb)  ส่งเมาส์/คีย์จริงเข้าเครื่องที่รัน"""
import os
import sys
import tempfile
import threading
import time
import unittest

from PIL import Image
from pynput import keyboard, mouse

import macro_recorder as mr

Key, Button = keyboard.Key, mouse.Button
# บน Windows ใช้ virtual key เหมือนแป้นจริง ส่ง "a" ตรง ๆ จะกลายเป็น Unicode packet
A_KEY = keyboard.KeyCode.from_vk(0x41) if sys.platform == "win32" else "a"


def is_a(k):
    return getattr(k, "vk", None) == (0 if mr.MAC else 0x41) or getattr(k, "char", None) in ("a", "A")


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

    def test_mac_a_key_has_vk_zero(self):
        r = mr.Recorder()
        r.start()
        r.on_key(keyboard.KeyCode(vk=0, char="A"), True)
        r.on_key(keyboard.KeyCode(vk=0, char="a"), False)
        self.assertEqual([e["down"] for e in r.stop()], [True, False])

    def test_click_count(self):
        last, counts = (0, None), []
        for e in (click(0, 5, 5, True), click(0.2, 6, 5, True), click(0.4, 5, 5, True),
                  click(0.5, 50, 5, True), click(5, 50, 5, True)):
            last = mr._click_count(last, e)
            counts.append(last[0])
        self.assertEqual(counts, [1, 2, 3, 1, 1])

    def test_other_platform_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "m.json")
            mr.save_macro(p, [key(0, "enter", True)], ())
            with open(p) as f:
                text = f.read().replace(f'"{sys.platform}"', '"other"')
            with open(p, "w") as f:
                f.write(text)
            with self.assertRaisesRegex(ValueError, "ระบบปฏิบัติการอื่น"):
                mr.load_macro(p)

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
            self.assertEqual(mr.load_macro(p), (events, (1920, 1080), ""))
        for bad in ([], [{"t": 0, "type": "nope"}], [key(1, "enter", True), key(0, "enter", False)],
                    [key(0, "no_such_key", True)], [key(float("nan"), "enter", True)], [5],
                    [key("0.5", "enter", True)], [key(0, "enter", 1)], [click("0", 1, 1, True)],
                    [click(0, "5", 1, True)], [click(0, float("inf"), 1, True)], [ch(0, 5, vk=200)],
                    [ch(0, "a", vk=65.5)], [ch(0, None)]):
            with self.assertRaises(ValueError):
                mr.validate_events(bad)


def ch(t, c, down=True, vk=None):
    return {"t": t, "type": "key", "key": {"vk": vk, "char": c}, "down": down}


def click(t, x, y, down, button="left"):
    return {"t": t, "type": "click", "x": x, "y": y, "button": button, "down": down}


class Describe(unittest.TestCase):
    def check(self, events, *expected):
        self.assertEqual([text for _, text in mr.describe(mr.validate_events(events))], list(expected))

    def test_typing_and_shortcuts(self):
        self.check([ch(0, "ก"), ch(0.1, "ก", False), key(0.2, "space", True), key(0.2, "space", False),
                    key(0.3, "shift", True), ch(0.3, "B"), key(0.4, "shift", False),
                    key(0.5, "enter", True), key(0.6, "enter", True),
                    key(0.7, "ctrl_l", True), ch(0.8, "\x03", vk=67), key(0.9, "ctrl_l", False),
                    key(3, "cmd", True), key(3.1, "cmd", False)],
                   "พิมพ์ “ก B”", "กด Enter × 2", "กด Ctrl+C", "รอ 2.1 วินาที", "กด " + mr.MODIFIERS["cmd"])

    def test_mouse(self):
        self.check([click(0, 5, 5, True), click(0.1, 5, 5, False), click(0.2, 6, 5, True), click(0.3, 6, 5, False),
                    click(0.4, 50, 50, True, "right"), click(0.5, 50, 50, False, "right"),
                    click(0.6, 10, 10, True), {"t": 0.7, "type": "move", "x": 90, "y": 90}, click(0.8, 90, 90, False),
                    {"t": 0.9, "type": "scroll", "x": 1, "y": 1, "dx": 0, "dy": -1},
                    {"t": 1.0, "type": "scroll", "x": 1, "y": 1, "dx": 0, "dy": -2},
                    {"t": 1.1, "type": "move", "x": 7, "y": 8}],
                   "ดับเบิลคลิกซ้ายที่ (5, 5)", "คลิกขวาที่ (50, 50)", "ลากเมาส์ซ้าย (10, 10) → (90, 90)",
                   "หมุนล้อเมาส์ลง 3 ครั้ง", "เลื่อนเมาส์ไปที่ (7, 8)")


    def test_edge_cases(self):
        self.check([key(0, "ctrl_l", True), key(0.1, "ctrl_r", True), key(0.2, "ctrl_l", False),
                    ch(0.3, "\x03", vk=67), ch(0.4, "c", False, 67), key(0.5, "ctrl_r", False)], "กด Ctrl+C")
        self.check([click(0, 5, 5, True), click(0.1, 5, 5, False), click(0.2, 5, 5, True),
                    key(0.3, "ctrl_l", True), click(0.4, 90, 90, False), key(0.5, "ctrl_l", False)],
                   "คลิกซ้ายที่ (5, 5)", "Ctrl+ลากเมาส์ซ้าย (5, 5) → (90, 90)")
        self.check([{"t": 0, "type": "scroll", "x": 1, "y": 1, "dx": 3, "dy": -1}],
                   "หมุนล้อเมาส์ลง 1 ครั้ง", "หมุนล้อเมาส์ขวา 3 ครั้ง")
        self.check([key(0, "ctrl_l", True), key(0, "alt_gr", True), ch(0.1, "€", vk=69),
                    key(0.2, "ctrl_l", False), key(0.2, "alt_gr", False)], "พิมพ์ “€”")
        self.check([key(0, "f5", True), key(8, "f5", False), click(8.1, 1, 1, True), click(10.1, 1, 1, False),
                    key(10.2, "cmd", True)],
                   "กด F5 ค้าง 8.0 วินาที", "คลิกซ้ายที่ (1, 1) ค้าง 2.0 วินาที", "กด " + mr.MODIFIERS["cmd"])
        self.check([ch(0, "\ud83d")], "กด อักขระพิเศษ")


class HistoryTest(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = d.name
        self.h = mr.History(os.path.join(d.name, "new", "folder"))

    def test_add_rename_delete(self):
        self.assertEqual(self.h.ids(), [])
        click = {"t": 0, "type": "click", "x": 960, "y": 540, "button": "left", "down": True}
        a = self.h.add([click], (1920, 1080), "one", Image.new("RGB", (1920, 1080)))
        b = self.h.add([key(0, "enter", True)], (1920, 1080), "two")
        self.assertEqual(self.h.ids(), [b, a])
        with Image.open(self.h.path(a, ".png")) as im:
            self.assertEqual(im.size, mr.THUMB_SIZE)
            self.assertEqual(im.getpixel((56, 31)), (255, 48, 48))   # จุดคลิกกลางจอ
        self.h.rename(a, "ใหม่")
        self.assertEqual(mr.load_macro(self.h.path(a)), ([click], (1920, 1080), "ใหม่"))
        self.h.delete(a)
        self.assertEqual(os.listdir(self.h.folder), [b + ".json"])

    def test_order_within_one_second_and_unusable_folder(self):
        e = [key(0, "enter", True)]
        a, b = self.h.add(e, (), "a"), self.h.add(e, (), "b")
        self.h.delete(a)
        c = self.h.add([ch(0, "\ud83d")], (), "x\ud83d")   # ครึ่งหนึ่งของอีโมจิ
        self.assertEqual(self.h.ids(), [c, b])
        self.assertEqual(mr.load_macro(self.h.path(c))[0], [ch(0, "\ud83d")])
        self.assertEqual(mr.History(self.h.path(b)).ids(), [])   # เป็นไฟล์ ไม่ใช่โฟลเดอร์

    def test_hotkeys_ignored_in_dialog(self):
        self.h.add([key(0, "enter", True)], (), "one")
        app = mr.App(self.h.folder)
        self.addCleanup(app.close)
        app.tree.selection_set(self.h.ids()[0])
        app.root.update()

        def ask(*a, **k):
            app.inbox.put(("play",))
            app.inbox.put(("record",))
            end = time.time() + 0.2
            while time.time() < end:
                app.root.update()
            self.assertFalse(app.playing or app.recorder.active)
            return False
        app.messagebox = type("Ask", (), {"askyesno": staticmethod(ask)})
        app.delete()
        self.assertFalse(app.in_dialog)

    def test_app_selects_from_history(self):
        a = self.h.add([key(0, "enter", True)], (1, 1), "one")
        b = self.h.add([key(0, "tab", True)], (1, 1), "two")
        with open(self.h.path("00-broken"), "w") as f:
            f.write("{")
        for i, text in enumerate(("[" * 100000, '{"version":1,"screen":5,"events":[]}',
                                  '{"version":1,"events":[{"t":"0.5","type":"click","x":1,"y":1,'
                                  '"button":"left","down":true}]}')):
            with open(self.h.path(f"0{i}-broken"), "w") as f:
                f.write(text)
        app = mr.App(self.h.folder)
        self.addCleanup(app.close)
        self.assertEqual(app.tree.get_children(), (b, a))
        for ident, name in ((a, "enter"), (b, "tab")):
            app.tree.selection_set(ident)
            app.root.update()
            self.assertEqual(app.events[0]["key"]["name"], name)
            self.assertIn(f"กด {name.title()}", app.steps.get(0))
            self.assertFalse(app.playing)   # คลิกเลือกแค่ดู ไม่รัน
        app.messagebox = type("Yes", (), {"askyesno": staticmethod(lambda *x, **k: True)})
        app.delete()
        self.assertEqual((app.events, app.tree.get_children()), ([], (a,)))
        app.simpledialog = type("Name", (), {"askstring": staticmethod(lambda *x, **k: "ชื่อ")})
        app.tree.selection_set(a)
        app.root.update()
        app.rename()
        app.root.update()
        self.assertEqual((app.name, app.current), ("ชื่อ", a))


class EndToEnd(unittest.TestCase):
    """โปรแกรมจริง + hook จริง: กด F8, ทำงาน, F8, F9 แล้วดูว่าระบบได้รับสิ่งเดิม"""

    def test_record_then_play(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        app = mr.App(folder.name)
        self.addCleanup(app.close)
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
        print("steps:", app.steps.get(0, "end"))
        # มาโครที่อัดต้องเข้าประวัติ ถูกเลือกไว้ และมีภาพ
        self.assertEqual(app.history.ids(), [app.current])
        self.assertEqual(app.tree.selection(), (app.current,))
        self.assertTrue(os.path.exists(app.history.path(app.current, ".png")))


if __name__ == "__main__":
    unittest.main()
