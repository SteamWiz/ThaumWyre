"""A fake app that speaks the WizLib app protocol, version 1, for tests.

Standard library only, and no WizLib. Run it as a script:

    python test/fake_app.py [options]

It reads JSON-RPC requests as JSON Lines on stdin and writes one response
line per request on stdout, until EOF. ``describe`` answers with
DEFAULT_DESCRIBE (or the script's ``describe``), and ``run`` replays the
script's responses for the command.

A script (``--script FILE``) is a JSON object:

    {"describe": {...},                       optional, a describe result
     "commands": {"NAME": RESPONSE or [RESPONSE, ...]}}

Each RESPONSE is ``{"result": ...}`` or ``{"error": ...}``; the fake app
adds ``jsonrpc`` and the request's ``id``. A list is replayed in order, and
its last response repeats. Without ``describe``, the script's commands are
described with empty inputs. Without a script, DEFAULT_SCRIPT is used, with
one command for each kind of response.

The ``echo`` command, in every script, answers ``ok`` with the request's
params as JSON in ``result``. A command not in the script is error -32602.

Options that make the app misbehave:

    --slow SECONDS     wait before each response
    --crash-after N    answer N requests, then exit with status 3 on reading
                       the next one, without answering it
    --exit-at-start    write a message to stderr and exit with status 1
                       before reading anything
    --garbage          write a line that isn't JSON instead of each response
    --wrong-id         answer with an id that wasn't sent (the request's id
                       plus 1000)
    --misbehave-after N
                       answer the first N requests properly; --slow,
                       --garbage and --wrong-id apply from the next one
    --protocol N       report protocol version N in describe
    --ignore-term      ignore SIGTERM, so that only SIGKILL stops the app

Options for checking what the app was given:

    --record FILE      append each request line, as read, to FILE
    --argv FILE        write the app's arguments (after the script's name)
                       to FILE as a JSON list, at start-up
    --stderr TEXT      write TEXT and a line feed to stderr at start-up

Arguments after ``--`` are accepted and ignored (they show up in --argv), so
that tests can pass arguments that look like ThaumWyre's options.
"""

import argparse
import json
import signal
import sys
import time


def _command(name, description, inputs=None, confirms=False,
             interactive=False):
    return {
        'name': name,
        'description': description,
        'inputs': inputs or {'type': 'object', 'properties': {}},
        'exclusive': [],
        'confirms': confirms,
        'interactive': interactive,
    }


MARKUP_INPUTS = {
    'type': 'object',
    'properties': {
        'markup': {'type': 'string', 'description': 'The new item'},
    },
    'required': ['markup'],
    'additionalProperties': False,
}

DEFAULT_DESCRIBE = {
    'protocol': 1,
    'app': {'name': 'fake', 'version': '1.0.0',
            'description': 'A fake app for tests'},
    'options': {
        'type': 'object',
        'properties': {
            'config': {'type': 'string', 'description': 'Config file'},
        },
        'additionalProperties': False,
    },
    'commands': [
        _command('echo', 'Answer with the params'),
        _command('ok', 'Run and answer ok'),
        _command('ok-empty', 'Run with no result or status'),
        _command('add', 'Add an item', MARKUP_INPUTS),
        _command('done', 'Mark items done', confirms=True),
        _command('incomplete', 'Select by position'),
        _command('fail-prepare', 'Fail while checking'),
        _command('fail-execute', 'Fail while running'),
        _command('cancel', 'Cancel itself'),
        _command('edit', 'Edit in an editor', interactive=True),
    ],
}

CONFIRM_ISSUE = {'input': None, 'problem': 'confirm',
                 'message': 'Done 1 item?', 'preview': 'Phone mom'}

DEFAULT_SCRIPT = {
    'commands': {
        'ok': {'result': {'outcome': 'ok', 'result': 'Phone mom',
                          'status': 'Added 1 item',
                          'messages': ['Saved']}},
        'ok-empty': {'result': {'outcome': 'ok', 'result': None,
                                'status': None, 'messages': []}},
        'add': [
            {'result': {'outcome': 'needs', 'issues': [
                {'input': 'markup', 'problem': 'missing',
                 'message': 'Item'},
                {'input': 'state', 'problem': 'invalid',
                 'message': "'later' is not one of done, todo",
                 'choices': ['done', 'todo'], 'default': 'todo'}],
                'messages': []}},
            {'result': {'outcome': 'ok', 'result': None,
                        'status': 'Phone mom', 'messages': []}},
        ],
        'done': [
            {'result': {'outcome': 'needs', 'issues': [CONFIRM_ISSUE],
                        'messages': ['Selected 1 item']}},
            {'result': {'outcome': 'ok', 'result': None,
                        'status': 'Review PR', 'messages': []}},
        ],
        'incomplete': {'error': {
            'code': -32001,
            'message': 'Selected by position; resubmit with filter '
                       '["id:A003KP"] to confirm',
            'data': {'issues': [CONFIRM_ISSUE]}}},
        'fail-prepare': {'error': {
            'code': -32002, 'message': "Can't read config",
            'data': {'phase': 'prepare', 'type': 'FileNotFoundError',
                     'messages': []}}},
        'fail-execute': {'error': {
            'code': -32002,
            'message': "Permission denied: '/home/sam/.busy/tasks.psv'",
            'data': {'phase': 'execute', 'type': 'PermissionError',
                     'messages': ['Writing tasks']}}},
        'cancel': {'error': {'code': -32003,
                             'message': 'No items selected'}},
        'edit': {'error': {
            'code': -32004, 'message': 'edit needs a person at a terminal',
            'data': {'messages': []}}},
    },
}


class FakeApp:

    def __init__(self, options):
        self.options = options
        script = DEFAULT_SCRIPT
        if options.script:
            with open(options.script, encoding='utf-8') as file:
                script = json.load(file)
        self.commands = {name: list(responses)
                         if isinstance(responses, list) else [responses]
                         for name, responses
                         in script.get('commands', {}).items()}
        if 'describe' in script:
            self.description = script['describe']
        elif script is DEFAULT_SCRIPT:
            self.description = DEFAULT_DESCRIBE
        else:
            self.description = dict(DEFAULT_DESCRIBE, commands=[
                _command(name, '') for name in ['echo', *self.commands]])
        if options.protocol is not None:
            self.description = dict(self.description,
                                    protocol=options.protocol)
        self.answered = 0

    def main(self, stdin, stdout):
        if self.options.argv:
            with open(self.options.argv, 'w', encoding='utf-8') as file:
                json.dump(sys.argv[1:], file)
        if self.options.stderr is not None:
            sys.stderr.write(self.options.stderr + '\n')
            sys.stderr.flush()
        if self.options.ignore_term:
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
        if self.options.exit_at_start:
            sys.stderr.write('fake: exiting at start-up as told\n')
            sys.exit(1)
        for line in stdin:
            if self.options.record:
                with open(self.options.record, 'a', encoding='utf-8') as f:
                    f.write(line)
            if not line.strip():
                continue
            if self.options.crash_after is not None \
                    and self.answered >= self.options.crash_after:
                sys.stderr.write('fake: crashing as told\n')
                sys.exit(3)
            response = self.handle(line)
            if response is None:
                continue
            misbehave = self.answered >= self.options.misbehave_after
            if misbehave and self.options.slow:
                time.sleep(self.options.slow)
            if misbehave and self.options.garbage:
                out = 'this is not JSON\n'
            else:
                if misbehave and self.options.wrong_id \
                        and response['id'] is not None:
                    response['id'] += 1000
                out = json.dumps(response) + '\n'
            stdout.write(out)
            stdout.flush()
            self.answered += 1

    def handle(self, line):
        """The response to one request line, or None for a notification."""
        try:
            request = json.loads(line)
        except ValueError:
            return error(None, -32700, 'Parse error')
        if not isinstance(request, dict):
            return error(None, -32600, 'Not a request object')
        if 'id' not in request:
            return None
        rid = request['id']
        if request.get('jsonrpc') != '2.0':
            return error(rid, -32600, 'Not JSON-RPC 2.0')
        method = request.get('method')
        params = request.get('params', {})
        if method == 'describe':
            if params != {}:
                return error(rid, -32602, 'describe takes no params')
            return {'jsonrpc': '2.0', 'id': rid, 'result': self.description}
        if method != 'run':
            return error(rid, -32601, f'Unknown method: {method}')
        if not isinstance(params, dict):
            return error(rid, -32602, 'params must be an object')
        command = params.get('command')
        if command == 'echo':
            return {'jsonrpc': '2.0', 'id': rid, 'result': {
                'outcome': 'ok', 'result': json.dumps(params),
                'status': None, 'messages': []}}
        if command not in self.commands:
            return error(rid, -32602, f'Unknown command: {command}')
        responses = self.commands[command]
        reply = responses.pop(0) if len(responses) > 1 else responses[0]
        return {'jsonrpc': '2.0', 'id': rid, **reply}


def error(rid, code, message):
    return {'jsonrpc': '2.0', 'id': rid,
            'error': {'code': code, 'message': message}}


def parse(args):
    parser = argparse.ArgumentParser(prog='fake')
    parser.add_argument('--script')
    parser.add_argument('--slow', type=float)
    parser.add_argument('--crash-after', type=int)
    parser.add_argument('--exit-at-start', action='store_true')
    parser.add_argument('--garbage', action='store_true')
    parser.add_argument('--wrong-id', action='store_true')
    parser.add_argument('--misbehave-after', type=int, default=0)
    parser.add_argument('--protocol', type=int)
    parser.add_argument('--ignore-term', action='store_true')
    parser.add_argument('--record')
    parser.add_argument('--argv')
    parser.add_argument('--stderr')
    parser.add_argument('passed', nargs='*')
    return parser.parse_args(args)


if __name__ == '__main__':
    FakeApp(parse(sys.argv[1:])).main(sys.stdin, sys.stdout)
