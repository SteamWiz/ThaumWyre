import json
import sys

import anyio

from thaumwyre.command import AppCommand, UsageError, to_json
from thaumwyre.process import AppProcess
from thaumwyre.protocol import AppError, Ok


class RunCommand(AppCommand):
    """Start the app, send one ``run`` request and print the response as
    JSON: ``{"result": ...}`` for an outcome (``ok`` or ``needs``),
    ``{"error": ...}`` for an error response."""

    name = 'run'

    @classmethod
    def add_args(cls, parser):
        parser.add_argument(
            '--command', dest='command_name', metavar='COMMAND',
            help="the app's command to run (required)")
        parser.add_argument(
            '--inputs', default='{}', metavar='JSON',
            help="the command's inputs, as a JSON object (default {})")
        parser.add_argument(
            '--confirm', action='store_true',
            help="confirm the command (the request's confirm is true)")
        parser.add_argument(
            '--stream', metavar='FILE',
            help="send FILE's text (UTF-8) as the request's stream; - is "
                 "ThaumWyre's stdin")
        super().add_args(parser)

    @AppCommand.wrap
    def execute(self):
        if not self.command_name:
            raise UsageError("--command is required")
        app, args = self.split_app()
        inputs = self.parse_inputs()
        stream = self.read_stream()
        response = anyio.run(self.send, app, args, inputs, stream)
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
        confirm = True if self.confirm else None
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
