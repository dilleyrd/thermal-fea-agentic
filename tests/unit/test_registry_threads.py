"""The element registry answers correctly while its built-in types are still being imported."""

from __future__ import annotations

import subprocess
import sys

SCRIPT = """
import sys, threading, time
from importlib.abc import MetaPathFinder

class Slow(MetaPathFinder):
    # holds the import of the element module open, as a busy computer can
    def find_spec(self, name, path, target=None):
        if name == "thermalfea.core.elements":
            started.set()
            time.sleep(0.5)

started = threading.Event()
sys.meta_path.insert(0, Slow())
from thermalfea.core import registry
assert "thermalfea.core.elements" not in sys.modules, "imported early: the test proves nothing"
said = {}

def ask(who):
    try:
        said[who] = registry.element("Q4").name
    except Exception as e:
        said[who] = str(e)

first = threading.Thread(target=ask, args=("first",))
first.start()
assert started.wait(10)
second = threading.Thread(target=ask, args=("second",))
second.start()
first.join(); second.join()
sys.stdout.write(f"{said['first']} {said['second']}")
"""


def test_a_second_thread_waits_for_the_built_in_element_types() -> None:
    out = subprocess.run([sys.executable, "-c", SCRIPT], capture_output=True, text=True,
                         timeout=60)
    assert out.returncode == 0, out.stderr
    assert out.stdout == "Q4 Q4"
