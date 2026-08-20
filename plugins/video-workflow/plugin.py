"""P0 shell for the video workflow plugin.

The existing workflow remains in core until later migration phases. Enabling
this shell is intentionally side-effect free.
"""


class VideoWorkflowPlugin:
    def register(self, context) -> None:
        self.context = context


def create_plugin():
    return VideoWorkflowPlugin()
