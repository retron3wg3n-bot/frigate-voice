# FILE: test_threads.py - an automated test that guards against the voice input crash fixed in 0.2.1.
"""Thread subclasses must not reuse names that threading.Thread sets on each instance.

Python 3.13 added `self._handle` to every Thread; a method called `_handle` was hidden by it
and voice input crashed on the first recognised phrase ("'_ThreadHandle' object is not callable").
"""
# For examining classes.
import inspect
# Python's threads.
import threading

# The file being tested.
from frigate_voice import speech_in


# No listener method may share a name with one of Python's own thread attributes.
def test_thread_methods_not_shadowed_by_thread_attributes():
    # The names Python gives to every thread.
    instance_attrs = set(threading.Thread().__dict__)
    # Go through each class in speech_in.py.
    for name, cls in inspect.getmembers(speech_in, inspect.isclass):
        # If it isn't one of our threads...
        if not issubclass(cls, threading.Thread) or cls is threading.Thread:
            # ...skip it.
            continue
        # The names of its own methods.
        own = {n for n, v in vars(cls).items() if callable(v)}
        # The names in both lists.
        clash = own & instance_attrs
        # There must be none.
        assert not clash, f"{name} methods hidden by Thread attributes: {sorted(clash)}"
