import sys
from time import sleep, time
from threading import Thread
from functools import wraps
from contextlib import contextmanager

# Warning: signal is apparently unavailable on windows.
import signal

class Timeout(Exception): pass

RING_AGAIN = 0.01    # seconds between the alarms of `timelimit`, once time is up
PATIENCE = 1.0       # seconds that `timelimit` waits for a finalizer to end


def _exception_would_be_dropped(frame):
    "Is `frame` inside of a `__del__` method, or of the hook that reports what those raise?"
    hook = sys.unraisablehook
    hook = getattr(getattr(hook, 'func', hook), '__code__', None)     # `func`: it may be a partial
    while frame is not None:
        if frame.f_code.co_name == '__del__' or frame.f_code is hook:
            return True
        frame = frame.f_back
    return False


@contextmanager
def timelimit(seconds, sig=signal.SIGALRM):
    """
    A decorator to limit a function to `timeout` seconds, raising `Timeout`.
    if it takes longer.

    >>> def meaningoflife():
    ...     sleep(.2)
    ...     return 42
    >>>
    >>> timelimit(.1)(meaningoflife)()
    Traceback (most recent call last):
        ...
    arsenal.robust.Timeout: Call took longer than 0.1 seconds.
    >>> timelimit(1)(meaningoflife)()
    42

    >>> with timelimit(.2):
    ...     sleep(1)
    Traceback (most recent call last):
        ...
    arsenal.robust.Timeout: Call took longer than 0.2 seconds.

    >>> with timelimit(.2):
    ...     sleep(.1)
    ...     print('finished')
    finished

    Once time is up, the alarm keeps ringing until the block ends, because a
    `Timeout` can get lost: Python drops an exception that is raised in a finalizer
    (`__del__`), and other code may catch it and carry on.  An alarm does nothing

     - in a finalizer, unless that takes more than a second, and
     - while the last `Timeout` is being handled, so that `finally` and `except`
       blocks have the time they need.

    """
    if seconds is None:
        yield
        return

    raised = None
    waited = 0

    def signal_handler(signum, frame):
        nonlocal raised, waited
        if waited < PATIENCE and _exception_would_be_dropped(frame):
            waited += RING_AGAIN
            return
        # Is the last `Timeout` still on its way out?  It is if it is the exception
        # that is being handled, or led to it.  Otherwise it was lost.
        e = sys.exc_info()[1]
        seen = set()
        while e is not None and id(e) not in seen:
            if e is raised:
                return
            seen.add(id(e))
            e = e.__context__
        waited = 0
        raised = Timeout(f'Call took longer than {seconds} seconds.')
        raise raised

    old_handler = signal.signal(sig, signal_handler)
    old_delay, old_interval = signal.setitimer(signal.ITIMER_REAL, seconds, RING_AGAIN)
    start = time()
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0, 0)   # cancel our timer
        signal.signal(sig, old_handler)              # restore the prior handler
        raised = None                                # it holds on to the frames of the block
        if old_delay > 0:
            # There was an enclosing timer (an outer timelimit, or pytest-timeout's
            # signal method).  Restore IT minus the time we just consumed -- restoring
            # the stale entry-time remaining lets a loop of timelimit() calls keep
            # resetting the outer deadline so it never fires.
            remaining = old_delay - (time() - start)
            signal.setitimer(signal.ITIMER_REAL, max(remaining, 1e-6), old_interval)

timelimit.Timeout = Timeout

#_______________________________________________________________________________
#

def retry_apply(fn, args, kwargs=None, tries=2, pause=None, suppress=(Exception,),
                allow=(NameError, NotImplementedError)):
    """
    Attempt to call `fn` up to `tries` times with the `args` as arguments

    `suppress`: exceptions to be ignored up to the last retry-attempt.
    `allow`:    exceptions which will not be suppressed; this helps avoid
                stupid mistakes such as NameErrors and NotImplementedErrors.
    """
    if kwargs is None:
        kwargs = {}
    for i in range(tries):
        try:
            return fn(*args, **kwargs)
        except allow:          # raise these exceptions
            raise
        except suppress:
            if i == tries - 1:  # the last iteration
                raise
        if pause is not None: sleep(pause)


def retry(tries=2, pause=None, suppress=(Exception,), allow=(NameError, NotImplementedError)):
    def retry1(f):
        @wraps(f)
        def retry2(*args, **kw):
            return retry_apply(f, args, kw, tries=tries, pause=pause, suppress=suppress, allow=allow)
        return retry2
    return retry1

