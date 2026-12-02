"""Attach to shared memory whose unlink is owned by the host."""

import os
import sys
from multiprocessing import resource_tracker, shared_memory


def attach_host_segment(name: str) -> shared_memory.SharedMemory:
    if sys.version_info >= (3, 13):
        return shared_memory.SharedMemory(name=name, track=False)
    segment = shared_memory.SharedMemory(name=name)
    if os.name == "posix":
        resource_tracker.unregister(segment._name, "shared_memory")
    return segment
