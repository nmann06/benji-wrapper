import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# A child that times out on a process, as claude_print, jarvis_settings.run and the rest do,
# then lets the loop close. Python reports a process that wasn't waited for only at exit.
CHILD = """
import asyncio, sys
from jarvis_code.engine import reap

async def main(cleanup):
    proc = await asyncio.create_subprocess_exec(
        "sleep", "30", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        await asyncio.wait_for(proc.communicate(), 0.2)
    except asyncio.TimeoutError:
        if cleanup == "reap":
            await reap(proc)
        else:
            proc.kill()

asyncio.run(main(sys.argv[1]))
"""


def run_child(cleanup):
    done = subprocess.run([sys.executable, "-c", CHILD, cleanup], cwd=ROOT, capture_output=True,
                          text=True, timeout=30)
    assert done.returncode == 0, done.stderr
    return done.stderr


def test_kill_alone_warns_at_exit():
    """The bug: a killed process nobody waited for."""
    assert "Event loop is closed" in run_child("kill")


def test_reap_leaves_nothing_to_warn_about():
    assert run_child("reap") == ""
