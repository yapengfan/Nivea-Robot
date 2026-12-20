"""Black-box protocol tests. Run with Python 3 and an optional simulator path."""

from pathlib import Path
import re
import subprocess
import sys
import unittest


SIMULATOR = Path(__file__).resolve().parents[1] / "build" / "robot-simulator.exe"
AWAKE = "state=awake face=(o_o)"
SLEEPING = "state=sleeping face=(-_-) zZ"
HAPPY = "state=happy face=(^_^)"
LISTENING = "state=listening face=(o_o)?"
THINKING = re.compile(r"state=thinking face=.+")
SPEAKING = "state=speaking face=(^o^)"
ERROR = "state=error face=(!_!)"
BAD_INPUT = re.compile(r"error.*")
STALE = "ignored stale-session"
INVALID = "ignored invalid-state"
UNAUTHORIZED = "ignored unauthorized"


def pose(motion, activity="idle", vision=0, drowsy=0, target=None):
    x, y = target or (r"-?\d+", r"-?\d+")
    return re.compile(rf"gaze_x={x} gaze_y={y} openness=\d+ tilt=-?\d+ nod=-?\d+ "
                      rf"drowsy={drowsy} motion={motion} activity={activity} vision={vision}")


class SimulatorTests(unittest.TestCase):
    def check_dialogue(self, *steps):
        # Each tuple is one input line followed by its exact expected output lines.
        commands = [step[0] for step in steps] + ["quit", "status"]
        data = ("\r\n".join(commands) + "\r\n").encode("latin1")
        result = subprocess.run([str(SIMULATOR)], input=data, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, b"")
        lines = result.stdout.decode("ascii").splitlines()
        expected = [AWAKE] + [line for step in steps for line in step[1:]]
        self.assertEqual(len(lines), len(expected), lines)
        for index, (line, wanted) in enumerate(zip(lines, expected), 1):
            with self.subTest(line=index):
                if isinstance(wanted, str):
                    self.assertEqual(line, wanted)
                else:
                    self.assertIsNotNone(wanted.fullmatch(line), line)

    def test_original_commands(self):
        self.check_dialogue(
            ("info", "state=awake muted=0 session=0 remaining_ms=45000 fault=none"),
            ("advance 45000", SLEEPING), ("touch", "ok", HAPPY),
            ("advance 1199", HAPPY), ("advance 1", AWAKE),
            ("listen", "ok", LISTENING), ("touch", INVALID, LISTENING),
            ("speak", "ok", SPEAKING), ("voice-done", "ok", AWAKE),
            ("sleep", "ok", SLEEPING), ("wake", "ok", AWAKE))

    def test_late_callbacks_cannot_change_next_session(self):
        self.check_dialogue(
            ("listen", "ok", LISTENING), ("cancel 1", "ok", AWAKE),
            ("listen", "ok", LISTENING), ("think 1", STALE, LISTENING),
            ("think 2", "ok", THINKING), ("speak 1", STALE, THINKING),
            ("speak 2", "ok", SPEAKING), ("voice-done 1", STALE, SPEAKING),
            ("voice-error 1", STALE, SPEAKING), ("cancel 1", STALE, SPEAKING),
            ("info", "state=speaking muted=0 session=2 remaining_ms=60000 fault=none"),
            ("voice-done 2", "ok", AWAKE))

    def test_interruptions(self):
        self.check_dialogue(
            ("listen", "ok", LISTENING), ("mute", "ok", AWAKE),
            ("listen", INVALID, AWAKE), ("wake-word", INVALID, AWAKE),
            ("info", "state=awake muted=1 session=0 remaining_ms=45000 fault=none"),
            ("unmute", "ok", AWAKE), ("wake-word", "ok", LISTENING),
            ("speak", "ok", SPEAKING), ("sleep", "ok", SLEEPING),
            ("voice-done 2", STALE, SLEEPING))

    def test_voice_faults_and_recovery(self):
        for cause, steps in [
            ("voice-error", [("voice-error 1", "ok", ERROR)]),
            ("listen-timeout", [("advance 12000", ERROR)]),
            ("think-timeout", [("think", "ok", THINKING), ("advance 20000", ERROR)]),
            ("speak-timeout", [("speak", "ok", SPEAKING), ("advance 60000", ERROR)]),
        ]:
            with self.subTest(fault=cause):
                self.check_dialogue(
                    ("listen", "ok", LISTENING), *steps,
                    ("info", f"state=error muted=0 session=0 remaining_ms=2000 fault={cause}"),
                    ("advance 1999", ERROR), ("advance 1", AWAKE),
                    ("info", "state=awake muted=0 session=0 remaining_ms=45000 fault=none"))

    def test_touch_gestures(self):
        def tap(state):
            return [("down", "ok", state), ("advance 60", state), ("up", "ok", state)]
        self.check_dialogue(
            *tap(AWAKE), ("advance 299", AWAKE), ("advance 1", HAPPY),
            ("advance 1200", AWAKE),
            *tap(AWAKE), ("advance 100", AWAKE), *tap(AWAKE), ("advance 100", LISTENING),
            *tap(LISTENING), ("advance 100", LISTENING), *tap(LISTENING), ("advance 100", AWAKE),
            ("down", "ok", AWAKE), ("advance 799", AWAKE), ("advance 1", SLEEPING),
            ("advance 1000", SLEEPING), ("up", "ok", SLEEPING), ("advance 400", SLEEPING))

    def test_environment_and_pose(self):
        self.check_dialogue(
            ("activity work", "ok", AWAKE), ("sound 100", "ok", AWAKE),
            ("pose", pose("still", "work")), ("activity study", "ok", AWAKE),
            ("pose", pose("still", "study")), ("activity game", "ok", AWAKE),
            ("pose", pose("still", "game")), ("activity idle", "ok", AWAKE),
            ("sound 100", "ok", AWAKE), ("pose", pose("turn")),
            ("look -100 100", "ok", AWAKE), ("pose", pose("track", target=(-100, 100))),
            ("light 0", "ok", AWAKE), ("advance 8000", AWAKE), ("pose", pose("rest", drowsy=1)),
            ("light 100", "ok", AWAKE), ("pose", pose("still")),
            ("hour 23", "ok", AWAKE), ("pose", pose("rest", drowsy=1)))

    def test_single_use_vision_grant(self):
        self.check_dialogue(
            ("object 30 -5", UNAUTHORIZED, AWAKE), ("vision on", "ok", AWAKE),
            ("pose", pose("still", vision=1)), ("object 101 1", BAD_INPUT),
            ("object 30 -5", "ok", AWAKE), ("pose", pose("track", target=(30, -5))),
            ("object 0 0", UNAUTHORIZED, AWAKE),
            ("vision on", "ok", AWAKE), ("advance 10000", AWAKE),
            ("object 0 0", UNAUTHORIZED, AWAKE),
            ("vision on", "ok", AWAKE), ("vision off", "ok", AWAKE),
            ("object 0 0", UNAUTHORIZED, AWAKE),
            ("vision on", "ok", AWAKE), ("sleep", "ok", SLEEPING),
            ("vision on", INVALID, SLEEPING), ("presence 1", "ok", SLEEPING),
            ("wake", "ok", AWAKE), ("object 0 0", UNAUTHORIZED, AWAKE))

    def test_device_inputs(self):
        self.check_dialogue(
            ("hardware", "device=simulator"), ("tilt 46", BAD_INPUT), ("tilt -46", BAD_INPUT),
            ("tilt -30", "ok", AWAKE), ("pose", pose("turn", target=(30, 0))),
            ("tilt 30", "ok", AWAKE), ("pose", pose("turn", target=(-30, 0))),
            ("tilt 0", "ok", AWAKE), ("pose", pose("still", target=(0, 0))),
            ("progress 101", BAD_INPUT), ("progress 85", "ok", AWAKE),
            ("progress 100", "ok", HAPPY), ("advance 1200", AWAKE),
            ("progress 100", "ok", AWAKE), ("advance 45000", SLEEPING),
            ("presence 1", "ok", AWAKE), ("wake-word", "ok", LISTENING))

    def test_invalid_lines_are_discarded_and_clock_rolls_over(self):
        bad = ["advance -1", "advance 4294967296", "advance 2ms", "advance 1 2",
               "speak 0", "cancel 4294967296", "think x", "voice-done 1 2",
               "hour 24", "sound -1", "light 101", "vision 1", "look 1", "object 1 2 3",
               "look -101 0", "presence 2", "activity meeting", "look 1 -",
               "sleep" + " " * 59, "sleep\0", "slee\x01p", "\x1asleep", "\xffsleep", "unknown"]
        self.check_dialogue(
            ("",), *((command, BAD_INPUT) for command in bad), ("status" + " " * 57, AWAKE),
            ("advance 4294967295", SLEEPING), ("wake", "ok", AWAKE),
            ("advance 44999", AWAKE), ("advance 1", SLEEPING))


if __name__ == "__main__":
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        SIMULATOR = Path(sys.argv.pop(1)).resolve()
    unittest.main()
