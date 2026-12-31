import json
import sys

import anyio
from wizlib.inputs import Input

from thaumwyre.command import AppCommand, UsageError, to_json
from thaumwyre.process import AppProcess
from thaumwyre.protocol import AppError, Ok


class RunCommand(AppCommand):
    """Start the app, send one ``run`` request and print the response as
    JSON: ``{"result": ...}`` for an outcome (``ok`` or ``needs``),
    ``{"error": ...}`` for an error response."""

    name = 'run'

    command_name: str = Input(
        name='command', help="the app's command to run (required)")
    inputs: str = Input(
        '{}', help="the command's inputs, as a JSON object (default {})")
    confirm_run: bool = Input(
        False, name='confirm',
        help="confirm the command (the request's confirm is true)")
    stream: str = Input(
        help="send STREAM's text (UTF-8) as the request's stream; - is "
             "ThaumWyre's stdin")

    def prepare(self):
        if not self.command_name:
            raise UsageError("--command is required")
        super().prepare()
        self.app_inputs = self.parse_inputs()

    @AppCommand.wrap
    def execute(self):
        stream = self.read_stream()
        response = anyio.run(self.send, self.app_name, self.app_args,
                             self.app_inputs, stream)
        return to_json(response)

    def parse_inputs(self) -> dict:
        try:
            inputs = json.loads(self.inputs)
        except ValueError as error:
            raise UsageError(f"--inputs isn't JSON: {error}")
        if not isinstance(inputs, dict):
            raise UsageError("--inputs must be a JSON object")
        return inputs

    def read_stream(self) -> str | None:
        if self.stream is None:
            return None
        if self.stream == '-':
            return sys.stdin.buffer.read().decode('utf-8')
        with open(self.stream, encoding='utf-8') as file:
            return file.read()

    async def send(self, app, args, inputs, stream) -> dict:
        confirm = True if self.confirm_run else None
        async with AppProcess(app, args) as process:
            try:
                outcome = await process.run(
                    self.command_name, inputs, confirm, stream)
            except AppError as error:
                return {'error': error_json(error)}
        return {'result': outcome_json(outcome)}


def outcome_json(outcome) -> dict:
    """An outcome as the protocol's result object."""
    if isinstance(outcome, Ok):
        return {'outcome': 'ok', 'result': outcome.result,
                'status': outcome.status, 'messages': outcome.messages}
    return {'outcome': 'needs', 'issues': [i.raw for i in outcome.issues],
            'messages': outcome.messages}


def error_json(error: AppError) -> dict:
    """An error response's error object."""
    result = {'code': error.code, 'message': error.message}
    if error.data is not None:
        result['data'] = error.data
    return result
