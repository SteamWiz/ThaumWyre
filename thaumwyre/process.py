"""Running an app as a process and talking to it over the WizLib app
protocol.

An :class:`AppProcess` starts the app with its arguments and no command,
which puts it in protocol mode. The app's stdin and stdout are pipes and its
stderr is passed through. Requests go one at a time, under a lock, through a
:class:`thaumwyre.protocol.Client`:

    async with AppProcess('busy', ['--config', 'busy.yml']) as app:
        print(app.description.commands)
        outcome = await app.run('add', {'markup': 'Phone mom'})

Starting means starting the process and sending ``describe``. The app is
refused (:class:`AppStartFailed`) if it isn't found, can't be executed or
speaks a protocol version ThaumWyre doesn't accept, and also after
:data:`MAX_STARTS` failed starts in a row (the app exits, writes something
that isn't a response or doesn't answer in time).

Each call either returns the app's answer (:class:`Ok` or :class:`Needs`) or
raises:

- :class:`thaumwyre.protocol.AppError` (or a subclass) for an error response.
  The app is fine and keeps running.
- :class:`thaumwyre.protocol.SessionError` if the app exited
  (:class:`AppExited`), wrote something that isn't a protocol response
  (:class:`ProtocolViolation`) or didn't answer within the timeout
  (:class:`AppTimeout`). The outcome is unknown. The process is killed and
  restarted, and ``describe`` is checked again, before the error is raised.
- :class:`AppStartFailed` if the app can't be started (again). That's final:
  every later call raises it too.

Killing means SIGTERM, then SIGKILL if the app is still running
``kill_after`` seconds later. A cancelled call kills the app too; the new
process is started by the next call.

In fresh mode (``fresh=True``), every call starts its own process (and checks
``describe``), and stops it again afterwards.
"""

from __future__ import annotations

import shutil
from collections.abc import Sequence
from contextlib import suppress
from subprocess import PIPE
from typing import Any

import anyio
from anyio.abc import Process
from anyio.streams.buffered import BufferedByteReceiveStream

from thaumwyre.protocol import (
    AppError, Client, Description, Needs, Ok, ProtocolViolation, Request,
    SessionError, UnsupportedVersion)


#: The most seconds one call may take (including starting the app, in fresh
#: mode, and the ``describe`` of each start).
DEFAULT_TIMEOUT = 120

#: Seconds between SIGTERM and SIGKILL.
KILL_AFTER = 5

#: Failed starts in a row before the app is given up on.
MAX_STARTS = 3

#: The longest response line accepted, in bytes.
MAX_LINE = 64 * 1024 * 1024


class AppTimeout(SessionError):
    """The app didn't answer within the timeout. It was killed, and the
    outcome of the request is unknown."""

    def __init__(self, seconds: float):
        super().__init__(f"The app didn't answer within {seconds:g} s")
        self.seconds = seconds


class AppStartFailed(Exception):
    """The app can't be started, or was refused at start-up. Final: the
    :class:`AppProcess` doesn't try again."""


class _Session:
    """One app process and its protocol client."""

    def __init__(self, process: Process, kill_after: float):
        self.process = process
        self.client = Client()
        self.stdout = BufferedByteReceiveStream(process.stdout)
        self.kill_after = kill_after

    async def call(self, request: Request):
        """Send the request and parse the response line."""
        try:
            await self.process.stdin.send(request.line.encode('ascii'))
        except (anyio.BrokenResourceError, anyio.ClosedResourceError):
            pass  # The app has gone: reading gives the end of its stdout.
        try:
            line = await self.stdout.receive_until(b'\n', MAX_LINE)
        except anyio.IncompleteRead:
            return self.client.receive(b'')  # The end of the app's stdout
        except anyio.DelimiterNotFound:
            line = None
        # A long line that arrived in one piece isn't caught above.
        if line is None or len(line) > MAX_LINE:
            self.client.abandon()
            raise ProtocolViolation(
                f"Response line longer than {MAX_LINE} bytes")
        return self.client.receive(line + b'\n')

    async def stop(self, graceful: bool):
        """Stop the process. Graceful: close its stdin and give it
        ``kill_after`` seconds to exit. Then SIGTERM, and SIGKILL if it's
        still running ``kill_after`` seconds later. Not cancellable."""
        process = self.process
        with anyio.CancelScope(shield=True):
            await process.stdin.aclose()
            if graceful:
                with anyio.move_on_after(self.kill_after):
                    await process.wait()
            for send in (process.terminate, process.kill):
                if process.returncode is not None:
                    break
                with suppress(ProcessLookupError):
                    send()
                with anyio.move_on_after(self.kill_after):
                    await process.wait()
            await process.aclose()


class AppProcess:
    """The app as a process, one request at a time. See the module's
    docstring.

    ``app`` is a name found on ``PATH`` or a path. ``args`` are passed to
    the app unchanged. ``timeout`` is the most seconds one call may take,
    ``kill_after`` the seconds between SIGTERM and SIGKILL. ``stderr`` is
    where the app's stderr goes, as for :mod:`subprocess` (``None``:
    ThaumWyre's own stderr)."""

    def __init__(self, app: str, args: Sequence[str] = (), *,
                 timeout: float = DEFAULT_TIMEOUT, fresh: bool = False,
                 kill_after: float = KILL_AFTER, stderr: Any = None):
        self.app = app
        self.args = list(args)
        self.timeout = timeout
        self.fresh = fresh
        self.kill_after = kill_after
        self.stderr = stderr
        #: The result of the latest ``describe``, checked at each start.
        self.description: Description | None = None
        #: Processes started, including failed starts.
        self.starts = 0
        self._session: _Session | None = None
        self._failure: str | None = None
        self._lock = anyio.Lock()

    @property
    def pid(self) -> int | None:
        """The running process's id, if there is one."""
        return self._session.process.pid if self._session else None

    async def __aenter__(self) -> AppProcess:
        await self.start()
        return self

    async def __aexit__(self, *exc):
        await self.aclose()

    async def start(self) -> Description:
        """Start the app, if it isn't running, and return its description.
        In fresh mode, the process is stopped again."""
        async with self._lock:
            if self._session is None:
                await self._start()
            await self._done()
            return self.description

    async def run(self, command: str, inputs: dict | None = None,
                  confirm: bool | None = None,
                  stream: str | None = None) -> Ok | Needs:
        """Send one ``run`` request and return the outcome. See the module's
        docstring for what it raises."""
        async with self._lock:
            session = self._session or await self._start()
            request = session.client.run(command, inputs, confirm, stream)
            try:
                with anyio.fail_after(self.timeout):
                    outcome = await session.call(request)
            except AppError:
                await self._done()
                raise
            except TimeoutError:
                await self._restart()
                raise AppTimeout(self.timeout) from None
            except SessionError:
                await self._restart()
                raise
            except BaseException:
                # Cancelled: kill it now, and start again on the next call.
                await self._kill()
                raise
            await self._done()
            return outcome

    async def aclose(self):
        """Stop the app: close its stdin and give it ``kill_after`` seconds
        to exit before killing it."""
        with anyio.CancelScope(shield=True):
            async with self._lock:
                if self._session is not None:
                    session, self._session = self._session, None
                    await session.stop(graceful=True)

    # --- Internals; the lock is held ---

    async def _done(self):
        """After a call that got an answer: fresh mode stops the app."""
        if self.fresh and self._session is not None:
            session, self._session = self._session, None
            await session.stop(graceful=True)

    async def _kill(self):
        if self._session is not None:
            session, self._session = self._session, None
            await session.stop(graceful=False)

    async def _restart(self):
        """After a session error: kill the app and, unless in fresh mode,
        start it again."""
        await self._kill()
        if not self.fresh:
            await self._start()

    def _refuse(self, message: str):
        self._failure = message
        raise AppStartFailed(message)

    async def _start(self) -> _Session:
        """Start the process and check ``describe``, up to MAX_STARTS
        times."""
        if self._failure is not None:
            raise AppStartFailed(self._failure)
        path = shutil.which(self.app)
        if path is None:
            self._refuse(f"App not found or not executable: {self.app}")
        error = None
        for _ in range(MAX_STARTS):
            self.starts += 1
            try:
                process = await anyio.open_process(
                    [path, *self.args], stdin=PIPE, stdout=PIPE,
                    stderr=self.stderr)
            except OSError as oserror:
                self._refuse(f"Can't start {self.app}: {oserror}")
            session = _Session(process, self.kill_after)
            try:
                with anyio.fail_after(self.timeout):
                    description = await session.call(
                        session.client.describe())
            except UnsupportedVersion as refused:
                await session.stop(graceful=False)
                self._refuse(f"Refusing {self.app}: {refused}")
            except TimeoutError:
                await session.stop(graceful=False)
                error = AppTimeout(self.timeout)
            except (SessionError, AppError) as failed:
                await session.stop(graceful=False)
                error = failed
            except BaseException:
                await session.stop(graceful=False)
                raise
            else:
                self.description = description
                self._session = session
                return session
        self._refuse(f"{self.app} failed to start {MAX_STARTS} times in a "
                     f"row; the last time: {error}")
