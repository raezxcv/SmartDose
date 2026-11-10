"""Safety regression checks for the 1.6 sketch's dispensing retry wiggle."""

from pathlib import Path
import re
import unittest

source = (Path(__file__).resolve().parent.parent / "SmartDose1.6.ino").read_text(encoding="utf-8")


def function_body(signature):
    start = source.index(signature + " {") + len(signature) + 2
    depth = 1
    for end in range(start, len(source)):
        depth += (source[end] == "{") - (source[end] == "}")
        if not depth:
            return source[start:end]
    raise ValueError("unclosed function")


class DispenseWiggleTests(unittest.TestCase):
    def test_slot_specific_wiggle_count(self):
        self.assertTrue("void wiggleDispenseServo(int baseAngle, int slot) {" in source,
                        "Wiggle helper must accept the compartment number")
        body = function_body("void wiggleDispenseServo(int baseAngle, int slot)")
        self.assertRegex(body, r"slot\s*==\s*2\s*\|\|\s*slot\s*==\s*10")
        self.assertRegex(body, r"\?\s*10\s*:\s*WIGGLE_CYCLES")
        self.assertRegex(source, r"const int WIGGLE_CYCLES\s*=\s*7\s*;")

    def test_wiggle_runs_for_each_attempt_but_stops_on_drop(self):
        cycle = function_body("bool executeDispenseCycle(int slot, int quantity, String triggerType, String scheduleId)")
        self.assertIn("wiggleDispenseServo(180, slot);", cycle)
        self.assertNotRegex(cycle, r"if\s*\(attempt\s*==\s*1\)\s*wiggleDispenseServo")
        body = function_body("void wiggleDispenseServo(int baseAngle, int slot)")
        self.assertGreaterEqual(body.count("pillDropLatched || digitalRead(LDR_PIN) == LDR_ACTIVE_LEVEL"), 2)


if __name__ == "__main__":
    unittest.main()
