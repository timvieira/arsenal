import gc
import signal
import sys
import weakref
from time import sleep, time

import pytest

from arsenal.assertions import assert_throws
from arsenal.robust import retry, retry_apply, timelimit, Timeout


def test_retry():

    class NotCalledEnough(Exception): pass
    class TroublsomeFunction(object):
        "Function-like object which must be called >=4 times before succeeding."
        def __init__(self):
            self.tries = 0
        def __call__(self, *args):
            self.tries += 1
            if self.tries > 4:
                return True
            else:
                raise NotCalledEnough

    f = TroublsomeFunction()
    assert retry_apply(f, (1,2,3), tries=5)
    assert f.tries == 5

    with assert_throws(NotCalledEnough):
        f = TroublsomeFunction()
        retry_apply(f, (10,), tries=2)

    def create_trouble(tries_needs, attempts):
        calls = []
        @retry(tries=attempts, pause=0.0)
        def troublesome(a, kw=None):
            "I'm a troublesome function!"
            assert a == 'A' and kw == 'KW'
            calls.append(1)
            if len(calls) < tries_needs:
                raise NotCalledEnough
            else:
                return 'the secret'
        assert troublesome.__doc__ == "I'm a troublesome function!"
        assert troublesome.__name__ == 'troublesome'
        troublesome('A', kw='KW')

    create_trouble(4, 4)

    with assert_throws(NotCalledEnough):
        create_trouble(4, 2)

    @retry(tries=4, pause=0.0)
    def broken_function():
        raise NotImplementedError

    with assert_throws(NotImplementedError):
        broken_function()


def test_timed():

    @timelimit(1.0)
    def sleepy_function(x): sleep(x)

    with assert_throws(Timeout):  # should timeout
        sleepy_function(3.0)

    sleepy_function(0.2)   # should succeed

    @timelimit(1)
    def raises_errors(): return 1/0
    with assert_throws(ZeroDivisionError):
        raises_errors()

    with timelimit(.2):
        sleep(.01)

    tic = time()
    lim = .2
    with assert_throws(Timeout):
        with timelimit(lim):
            sleep(lim + 1)
    toc = time()
    took = toc - tic
    # make sure we wait at least `lim`.
    assert took > lim
    # make sure that there isn't too much overhead
    assert abs(lim - took) < 0.001, abs(lim - took)


def spin(seconds):
    "Busy loop, so that every line is a chance for the alarm."
    end = time() + seconds
    while time() < end: pass


def test_timeout_waits_for_a_finalizer():
    # Python drops an exception that is raised inside of `__del__`.
    done, dropped = [], []

    class SlowToDie:
        def __del__(self):
            spin(.15)
            done.append('finalizer')

    old_hook, sys.unraisablehook = sys.unraisablehook, dropped.append
    try:
        tic = time()
        with assert_throws(Timeout):
            with timelimit(.05):
                x = SlowToDie()
                del x
                spin(3)
        assert time() - tic < 1
    finally:
        sys.unraisablehook = old_hook
    assert done == ['finalizer'] and not dropped


def test_timeout_stops_an_endless_finalizer():
    dropped = []

    class NeverDies:
        def __del__(self):
            spin(10)

    def hook(info):
        spin(.1)            # reporting takes time, and must not be interrupted either
        dropped.append(info.exc_type)

    old_hook, sys.unraisablehook = sys.unraisablehook, hook
    try:
        tic = time()
        with assert_throws(Timeout):
            with timelimit(.05):
                x = NeverDies()
                del x
                spin(10)
        assert time() - tic < 3
    finally:
        sys.unraisablehook = old_hook
    assert dropped == [Timeout]


def test_timeout_that_was_caught_rings_again():
    tic = time()
    with assert_throws(Timeout):
        with timelimit(.05):
            try:
                spin(3)
            except Exception:    # too broad
                pass
            spin(3)
    assert time() - tic < 1


@pytest.mark.parametrize('convert', [False, True])
def test_timeout_does_not_interrupt_clean_up(convert):
    done = []

    def helper():
        spin(.2)     # several alarms ring in here
        done.append('helper')

    with assert_throws(KeyError if convert else Timeout):
        with timelimit(.05):
            try:
                try:
                    spin(3)
                finally:
                    helper()
                    done.append('finally')
            except Timeout as e:
                helper()
                done.append('except')
                if convert:
                    raise KeyError from e
                raise
    assert done == ['helper', 'finally', 'helper', 'except']


def test_no_alarm_after_the_block():
    with assert_throws(Timeout):
        with timelimit(.05):
            spin(3)
    assert signal.getitimer(signal.ITIMER_REAL) == (0, 0)
    spin(.2)
    with timelimit(.1):
        pass
    spin(.2)


def test_nested_timelimits():
    # the inner one times out, and the outer one still counts
    tic = time()
    with assert_throws(Timeout):
        with timelimit(.3):
            with assert_throws(Timeout):
                with timelimit(.05):
                    spin(3)
            assert time() - tic < .25
            spin(3)
    assert .3 <= time() - tic < 1


def test_timelimit_releases_the_block():
    class Big: pass

    def f():
        x = Big()
        refs.append(weakref.ref(x))
        spin(3)

    refs = []
    gc.disable()
    try:
        with assert_throws(Timeout):
            with timelimit(.05):
                f()
        assert refs[0]() is None
    finally:
        gc.enable()
