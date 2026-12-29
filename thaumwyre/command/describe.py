import anyio

from thaumwyre.command import AppCommand, to_json
from thaumwyre.process import AppProcess


class DescribeCommand(AppCommand):
    """Start the app and print its ``describe`` result as JSON."""

    name = 'describe'

    @AppCommand.wrap
    def execute(self):
        app, args = self.split_app()
        description = anyio.run(self.describe, app, args)
        return to_json(description.raw)

    @staticmethod
    async def describe(app, args):
        async with AppProcess(app, args) as process:
            return process.description
