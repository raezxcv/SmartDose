#!/usr/bin/env python3
"""Check the actual sketch's task boundary without executing any hardware.

This is a conservative lexical call-graph check, not a C++ compiler or a timing
benchmark. Arduino compilation still checks the complete program separately.
Quoted literals (including the embedded PEM raw string) and comments are removed
before parsing, so diagnostics never include credentials or certificate bodies.
"""

from __future__ import annotations

import argparse
from collections import deque
from dataclasses import dataclass
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import unittest


PHYSICAL_ROOTS = (
    "setup", "loop", "handleButtons", "homeCarousel",
    "executeDispenseCycle", "triggerEmergencySOS",
)
CONTROL_WORDS = {"if", "for", "while", "switch", "catch", "sizeof", "alignof", "decltype"}
NETWORK_TYPES = {"HTTPClient", "WiFiClientSecure", "WiFiClient", "NetworkClientSecure"}
HARDWARE_TYPES = {"Servo", "RTC_DS3231", "LiquidCrystal_I2C", "Preferences", "TwoWire"}
NETWORK_GLOBAL_CALLS = {"configTime", "configTzTime", "getLocalTime"}
HARDWARE_GLOBAL_CALLS = {
    "digitalWrite", "digitalRead", "analogWrite", "analogRead", "pinMode",
    "attachInterrupt", "detachInterrupt", "ledcWrite", "ledcAttach", "esp_restart",
}
WIFI_BLOCKING_METHODS = {
    "begin", "reconnect", "disconnect", "scanNetworks", "waitForConnectResult",
    "hostByName", "softAP", "mode",
}
SIM_IO_METHODS = {"print", "println", "write", "read", "readString", "readBytes", "available", "flush"}
PRIMITIVES = {
    "bool", "char", "signed", "unsigned", "short", "int", "long", "float", "double",
    "int8_t", "uint8_t", "int16_t", "uint16_t", "int32_t", "uint32_t", "int64_t",
    "uint64_t", "size_t", "TickType_t", "const", "volatile",
}


def remove_literals_and_comments(source: str) -> str:
    """Preserve offsets/newlines while removing C++ comments and literals."""
    result = list(source)
    cursor = 0

    def blank(start: int, end: int) -> None:
        for position in range(start, end):
            if result[position] not in "\r\n":
                result[position] = " "

    while cursor < len(source):
        if source.startswith("//", cursor):
            end = source.find("\n", cursor + 2)
            end = len(source) if end < 0 else end
            blank(cursor, end)
            cursor = end
        elif source.startswith("/*", cursor):
            end = source.find("*/", cursor + 2)
            if end < 0:
                raise ValueError("Unterminated C++ block comment")
            end += 2
            blank(cursor, end)
            cursor = end
        else:
            raw = re.match(r'(?:u8|u|U|L)?R"([^ ()\\\t\r\n]{0,16})\(', source[cursor:])
            if raw:
                end = source.find(")" + raw.group(1) + '"', cursor + raw.end())
                if end < 0:
                    raise ValueError("Unterminated C++ raw string")
                end += len(raw.group(1)) + 2
                blank(cursor, end)
                cursor = end
            elif source[cursor] in "\"'":
                quote = source[cursor]
                end = cursor + 1
                while end < len(source):
                    if source[end] == "\\":
                        end += 2
                    elif source[end] == quote:
                        end += 1
                        break
                    else:
                        end += 1
                else:
                    raise ValueError("Unterminated C++ quoted literal")
                blank(cursor, min(end, len(source)))
                cursor = end
            else:
                cursor += 1
    cleaned = "".join(result)
    # A macro definition is not an invoked function. Preserve its line count.
    return re.sub(r"(?m)^[ \t]*\#(?:[^\n]*\\\n)*[^\n]*",
                  lambda match: re.sub(r"[^\r\n]", " ", match.group()), cleaned)


@dataclass(frozen=True)
class Token:
    value: str
    offset: int
    line: int


@dataclass
class Function:
    name: str
    line: int
    body: list[Token]
    name_offset: int
    brace_start: int
    brace_end: int


def tokens_for(source: str) -> list[Token]:
    cleaned = remove_literals_and_comments(source)
    return [Token(match.group(), match.start(), cleaned.count("\n", 0, match.start()) + 1)
            for match in re.finditer(r"[A-Za-z_]\w*|\d+|::|->|[^\s]", cleaned)]


def matching_pairs(tokens: list[Token]) -> dict[int, int]:
    stack: list[tuple[str, int]] = []
    pairs: dict[int, int] = {}
    closing = {")": "(", "}": "{", "]": "["}
    for index, token in enumerate(tokens):
        if token.value in {"(", "{", "["}:
            stack.append((token.value, index))
        elif token.value in closing:
            if not stack or stack[-1][0] != closing[token.value]:
                raise ValueError(f"Unbalanced C++ punctuation at line {token.line}")
            _, start = stack.pop()
            pairs[start] = index
            pairs[index] = start
    if stack:
        raise ValueError("Unbalanced C++ punctuation at end of sketch")
    return pairs


def functions_for(tokens: list[Token]) -> dict[str, Function]:
    pairs = matching_pairs(tokens)
    functions: dict[str, Function] = {}
    depth = 0
    for index, token in enumerate(tokens):
        if token.value == "{":
            if depth == 0 and index and tokens[index - 1].value == ")":
                opening = pairs[index - 1]
                if opening and re.fullmatch(r"[A-Za-z_]\w*", tokens[opening - 1].value):
                    name_token = tokens[opening - 1]
                    if name_token.value not in CONTROL_WORDS:
                        if name_token.value in functions:
                            raise ValueError(f"Overloaded/duplicate function {name_token.value}: add explicit parser support")
                        functions[name_token.value] = Function(
                            name_token.value, name_token.line, tokens[index + 1:pairs[index]],
                            name_token.offset, token.offset, tokens[pairs[index]].offset)
            depth += 1
        elif token.value == "}":
            depth -= 1
    return functions


def calls_in(function: Function) -> list[tuple[str, str | None, int]]:
    calls = []
    for index, token in enumerate(function.body[:-1]):
        if function.body[index + 1].value != "(" or not re.fullmatch(r"[A-Za-z_]\w*", token.value):
            continue
        if token.value in CONTROL_WORDS:
            continue
        receiver = None
        if index >= 2 and function.body[index - 1].value in {".", "->", "::"}:
            receiver = function.body[index - 2].value
        calls.append((token.value, receiver, token.line))
    return calls


def declared_objects(tokens: list[Token], types: set[str]) -> set[str]:
    names = set()
    for index, token in enumerate(tokens):
        if token.value not in types:
            continue
        following = index + 1
        while following < len(tokens) and tokens[following].value in {"const", "&", "*"}:
            following += 1
        if following < len(tokens) and re.fullmatch(r"[A-Za-z_]\w*", tokens[following].value):
            names.add(tokens[following].value)
    return names


def primitive_violations(function: Function, boundary: str, tokens: list[Token]) -> list[str]:
    network_objects = declared_objects(tokens, NETWORK_TYPES) | {"http", "client"}
    hardware_objects = declared_objects(tokens, HARDWARE_TYPES) | {"lcd", "rtc", "Wire", "dispenseServo", "gateServo"}
    violations = []
    body_values = {token.value for token in function.body}
    if boundary == "physical" and body_values & NETWORK_TYPES:
        violations.append("network client construction")
    if boundary in {"cloud", "sms"} and body_values & HARDWARE_TYPES:
        violations.append("hardware/persistence object construction")
    if boundary == "sms" and body_values & NETWORK_TYPES:
        violations.append("network client construction")
    for call, receiver, line in calls_in(function):
        if boundary == "physical":
            forbidden = (
                call in NETWORK_TYPES or call in NETWORK_GLOBAL_CALLS
                or call.startswith("esp_wifi_")
                or receiver in network_objects
                or (receiver == "WiFi" and call in WIFI_BLOCKING_METHODS)
                or (receiver == "sim" and call in SIM_IO_METHODS)
            )
        else:
            forbidden = (
                call in HARDWARE_TYPES or call in HARDWARE_GLOBAL_CALLS
                or call.startswith("nvs_") or receiver in hardware_objects
                or (receiver == "ESP" and call == "restart")
            )
            if boundary == "cloud":
                forbidden |= receiver == "sim" and call in (SIM_IO_METHODS | {"begin"})
            else:
                forbidden |= (
                    call in NETWORK_TYPES or call in NETWORK_GLOBAL_CALLS
                    or call.startswith("esp_wifi_") or receiver in network_objects
                    or receiver == "WiFi"
                )
        if forbidden:
            violations.append(f"{receiver + '.' if receiver else ''}{call} at line {line}")
    return violations


def queue_payload_errors(tokens: list[Token]) -> list[str]:
    pairs = matching_pairs(tokens)
    structs: dict[str, list[Token]] = {}
    enums = set()
    for index, token in enumerate(tokens[:-2]):
        if token.value == "struct" and tokens[index + 2].value == "{":
            structs[tokens[index + 1].value] = tokens[index + 3:pairs[index + 2]]
        if token.value == "enum":
            next_index = index + 2 if tokens[index + 1].value in {"class", "struct"} else index + 1
            enums.add(tokens[next_index].value)

    payloads = set()
    for index, token in enumerate(tokens):
        if token.value not in {"xQueueCreate", "xQueueCreateStatic"} or index + 1 >= len(tokens) or tokens[index + 1].value != "(":
            continue
        body = tokens[index + 2:pairs[index + 1]]
        for offset in range(len(body) - 3):
            if body[offset].value == "sizeof" and body[offset + 1].value == "(" and body[offset + 3].value == ")":
                payloads.add(body[offset + 2].value)

    errors = []
    if not payloads:
        return ["No statically typed queue payloads found; queue isolation cannot be checked"]

    def check_type(name: str, chain: tuple[str, ...]) -> None:
        if name in PRIMITIVES or name in enums:
            return
        if name in chain:
            errors.append("Recursive queue payload: " + " -> ".join((*chain, name)))
            return
        if name not in structs:
            errors.append("Unsupported queue payload type: " + " -> ".join((*chain, name)))
            return
        fields = structs[name]
        field_start = 0
        for index, token in enumerate(fields):
            if token.value != ";":
                continue
            field = fields[field_start:index]
            field_start = index + 1
            if not field:
                continue
            if any(item.value in {"*", "&", "(", ")", "<", ">", "="} for item in field):
                errors.append(f"Queue payload {name} contains a pointer/reference/object/method at line {field[0].line}")
                continue
            field_type = next((item.value for item in field if item.value not in {"const", "volatile", "signed", "unsigned"}), "")
            check_type(field_type, (*chain, name))

    for payload in sorted(payloads):
        check_type(payload, ())
    return sorted(set(errors))


def boundary_errors(source: str, roots: tuple[str, ...] = PHYSICAL_ROOTS) -> tuple[list[str], int]:
    tokens = tokens_for(source)
    functions = functions_for(tokens)
    errors = []
    task_roots = ("cloudTask", "smsTask") if "smsTask" in functions else ("cloudTask",)
    for root in (*roots, *task_roots):
        if root not in functions:
            errors.append(f"Required entry point {root} has no parsed definition")
            continue
        boundary = "cloud" if root == "cloudTask" else "sms" if root == "smsTask" else "physical"
        pending = deque([(root, [root])])
        seen = set()
        while pending:
            name, chain = pending.popleft()
            if name in seen:
                continue
            seen.add(name)
            function = functions[name]
            for violation in primitive_violations(function, boundary, tokens):
                errors.append(f"{boundary} boundary: {' -> '.join(chain)} -> {violation}")
            for call, receiver, _ in calls_in(function):
                if receiver is None and call in functions and call not in seen:
                    pending.append((call, [*chain, call]))
    errors.extend(queue_payload_errors(tokens))
    return errors, len(functions)


def run_debounce_runtime_check(source: str, workspace: Path) -> bool:
    """Compile the actual pure C++ button sampler to WASM and execute waveforms.

    The already-installed Android NDK supplies clang/wasm-ld; Node supplies the
    WASM runtime. This needs no ESP32, USB access, downloaded test library or
    reimplementation of the button algorithm in Python/JavaScript.
    """
    compiler = next(iter((workspace / ".tools/android-sdk/ndk").glob(
        "*/toolchains/llvm/prebuilt/*/bin/clang++.exe")), None)
    node_command = shutil.which("node")
    if not node_command and os.environ.get("LOCALAPPDATA"):
        node_command = next((str(candidate) for candidate in
            (Path(os.environ["LOCALAPPDATA"]) / "Programs/Python").glob(
                "Python*/Lib/site-packages/playwright/driver/node.exe")), None)
    if compiler is None or node_command is None:
        print("Debounce runtime check skipped: local NDK clang and Node are required.")
        return False
    tokens = tokens_for(source)
    functions = functions_for(tokens)
    sampler = functions.get("sampleButton")
    if sampler is None:
        raise ValueError("Actual sampleButton definition was not found for runtime checks")
    pairs = matching_pairs(tokens)
    state_type = None
    for index, token in enumerate(tokens[:-2]):
        if token.value == "struct" and tokens[index + 1].value == "DebouncedButton" and tokens[index + 2].value == "{":
            state_type = source[token.offset:tokens[pairs[index + 2]].offset + 1] + ";"
            break
    if state_type is None:
        raise ValueError("Actual DebouncedButton state type was not found")
    sampler_definition = "bool " + source[sampler.name_offset:sampler.brace_end + 1]
    harness = "using uint32_t = unsigned int;\n" + state_type + "\n" + sampler_definition + r'''
extern "C" int run_debounce_tests() {
  DebouncedButton key = {};
  if (sampleButton(key, false, 0)) return 1;
  if (sampleButton(key, true, 10)) return 2;
  if (sampleButton(key, true, 39)) return 3;
  if (!sampleButton(key, true, 40)) return 4;
  if (sampleButton(key, true, 41) || sampleButton(key, true, 100000)) return 5;
  if (sampleButton(key, false, 100001) || sampleButton(key, false, 100031)) return 6;
  if (sampleButton(key, true, 100032) || !sampleButton(key, true, 100062)) return 7;
  DebouncedButton bouncing = {};
  if (sampleButton(bouncing, true, 5) || sampleButton(bouncing, false, 20) ||
      sampleButton(bouncing, true, 25) || sampleButton(bouncing, true, 54)) return 8;
  if (!sampleButton(bouncing, true, 55) || sampleButton(bouncing, true, 56)) return 9;
  DebouncedButton heldAtBoot = {};
  if (sampleButton(heldAtBoot, true, 0) || !sampleButton(heldAtBoot, true, 30) ||
      sampleButton(heldAtBoot, true, 10000)) return 10;
  DebouncedButton wrapped = {};
  if (sampleButton(wrapped, true, 0xfffffff0U) || sampleButton(wrapped, true, 10) ||
      !sampleButton(wrapped, true, 14)) return 11;
  DebouncedButton otherKey = {};
  if (sampleButton(otherKey, true, 100063) || !sampleButton(otherKey, true, 100093)) return 12;
  return 0;
}
'''
    build_root = (workspace / ".tools/firmware-local-tests").resolve()
    if not build_root.is_relative_to(workspace.resolve()):
        raise ValueError("Test output path must stay inside the workspace")
    build_root.mkdir(parents=True, exist_ok=True)
    cpp_path = build_root / "button-sampler.cpp"
    wasm_path = build_root / "button-sampler.wasm"
    cpp_path.write_text(harness, encoding="utf-8")
    compiled = subprocess.run([
        str(compiler), "--target=wasm32-unknown-unknown", "-nostdlib", "-fno-exceptions",
        "-fno-rtti", "-fno-stack-protector", "-std=c++11", "-O0",
        "-Wl,--no-entry", "-Wl,--export=run_debounce_tests", str(cpp_path), "-o", str(wasm_path),
    ], capture_output=True, text=True, timeout=30)
    if compiled.returncode:
        raise ValueError("Button runtime harness could not compile: " + compiled.stderr.strip())
    runner = """const fs=require('fs');
WebAssembly.instantiate(fs.readFileSync(process.argv[1]),{}).then(({instance})=>{
const code=instance.exports.run_debounce_tests();
if(code!==0){console.error('Button waveform case '+code+' failed');process.exitCode=1;}
else console.log('Actual C++ button sampler passed: bounce, hold, release/repress, independent keys and millis rollover.');
}).catch(error=>{console.error(error.message);process.exitCode=1;});"""
    executed = subprocess.run([node_command, "-e", runner, str(wasm_path)],
                              capture_output=True, text=True, timeout=15)
    if executed.returncode:
        raise ValueError(executed.stderr.strip() or "Button runtime harness failed")
    print(executed.stdout.strip())
    return True


class ParserRegressionTests(unittest.TestCase):
    def test_literals_and_comments_do_not_create_calls(self):
        source = '''// WiFi.begin();
const char* pem = R"CERT(a ) } \" WiFi.begin(); {)CERT";
void local() { const char* text = "http.GET(); \\\" }"; /* sim.read(); */ }
'''
        functions = functions_for(tokens_for(source))
        self.assertEqual(set(functions), {"local"})
        self.assertNotIn("GET", [call[0] for call in calls_in(functions["local"])])

    def test_transitive_network_calls_are_detected(self):
        source = '''struct Message { int quantity; char patientUid[129]; };
void issue() { HTTPClient request; request.GET(); }
void local() { issue(); }
void cloudTask(void* arg) {}
void setup() { xQueueCreate(1, sizeof(Message)); }
'''
        errors, _ = boundary_errors(source, ("local", "setup"))
        self.assertTrue(any("local -> issue" in error for error in errors))

    def test_worker_cannot_call_motor_helpers(self):
        source = '''struct Message { bool ok; };
void move() { digitalWrite(25, 1); }
void cloudTask(void* arg) { move(); }
void setup() { xQueueCreate(1, sizeof(Message)); }
'''
        errors, _ = boundary_errors(source, ("setup",))
        self.assertTrue(any("cloudTask -> move -> digitalWrite" in error for error in errors))

    def test_task_creation_is_not_a_synchronous_call(self):
        source = '''struct Message { int quantity; char id[129]; };
void cloudTask(void* arg) { WiFi.begin(); }
void setup() { xQueueCreate(1, sizeof(Message)); xTaskCreate(cloudTask, 0); }
'''
        errors, _ = boundary_errors(source, ("setup",))
        self.assertEqual(errors, [])

    def test_dynamic_string_queue_payload_is_rejected(self):
        source = '''struct Message { String patientUid; };
void cloudTask(void* arg) {}
void setup() { xQueueCreate(1, sizeof(Message)); }
'''
        errors, _ = boundary_errors(source, ("setup",))
        self.assertTrue(any("Message -> String" in error for error in errors))

    def test_pointer_queue_payload_is_rejected(self):
        source = '''struct Message { char* id; };
void cloudTask(void* arg) {}
void setup() { xQueueCreate(1, sizeof(Message)); }
'''
        errors, _ = boundary_errors(source, ("setup",))
        self.assertTrue(any("pointer/reference" in error for error in errors))

    def test_worker_persistence_alias_is_detected(self):
        source = '''Preferences cache;
struct Message { bool ok; };
void save() { cache.putUInt(); }
void cloudTask(void* arg) { save(); }
void setup() { xQueueCreate(1, sizeof(Message)); }
'''
        errors, _ = boundary_errors(source, ("setup",))
        self.assertTrue(any("cloudTask -> save -> cache.putUInt" in error for error in errors))

    def test_worker_cannot_restart_device_directly(self):
        source = '''struct Message { bool ok; };
void cloudTask(void* arg) { ESP.restart(); }
void setup() { xQueueCreate(1, sizeof(Message)); }
'''
        errors, _ = boundary_errors(source, ("setup",))
        self.assertTrue(any("cloudTask -> ESP.restart" in error for error in errors))

    def test_cloud_cannot_wait_on_modem_uart(self):
        source = '''struct Message { bool ok; };
void cloudTask(void* arg) { sim.begin(); sim.println(); }
void smsTask(void* arg) { sim.begin(); sim.println(); }
void setup() { xQueueCreate(1, sizeof(Message)); }
'''
        errors, _ = boundary_errors(source, ("setup",))
        self.assertTrue(any("cloudTask -> sim.begin" in error for error in errors))
        self.assertTrue(any("cloudTask -> sim.println" in error for error in errors))
        self.assertFalse(any("sms boundary" in error for error in errors))

    def test_sms_worker_cannot_reach_network_or_actuators(self):
        source = '''struct Message { bool ok; };
void network() { HTTPClient request; request.GET(); }
void cloudTask(void* arg) {}
void smsTask(void* arg) { network(); digitalWrite(25, 1); }
void setup() { xQueueCreate(1, sizeof(Message)); }
'''
        errors, _ = boundary_errors(source, ("setup",))
        self.assertTrue(any("smsTask -> network" in error for error in errors))
        self.assertTrue(any("smsTask -> digitalWrite" in error for error in errors))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sketch", nargs="?", type=Path,
                        default=Path(__file__).resolve().parents[1] / "SmartDose.ino")
    parser.add_argument("--self-test", action="store_true", help="Test the lexical checker itself only")
    parser.add_argument("--debounce-only", action="store_true", help="Run the actual pure C++ button sampler only")
    args = parser.parse_args()
    if args.self_test:
        result = unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(ParserRegressionTests))
        return 0 if result.wasSuccessful() else 1
    try:
        source = args.sketch.read_text(encoding="utf-8-sig")
        if args.debounce_only:
            run_debounce_runtime_check(source, Path(__file__).resolve().parents[1])
            return 0
        errors, count = boundary_errors(source)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"Firmware isolation check could not run: {error}", file=sys.stderr)
        return 1
    if errors:
        print("Firmware task-boundary checks FAILED:", file=sys.stderr)
        for error in errors:
            print("- " + error, file=sys.stderr)
        return 1
    print(f"Firmware task-boundary checks passed: {count} functions; physical paths contain no blocking network/SMS calls; cloud task contains no hardware/persistence/UART calls; SMS task contains no network/hardware/persistence calls; queue payloads are POD.")
    try:
        run_debounce_runtime_check(source, Path(__file__).resolve().parents[1])
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"Firmware button checks FAILED: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
