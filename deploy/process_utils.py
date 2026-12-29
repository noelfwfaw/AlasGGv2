import os
import subprocess


def hidden_process_kwargs():
    """Return subprocess options that keep console programs out of sight on Windows.

    Background update checks run below the GUI process, which has no console of its
    own.  A console child such as cmd.exe or git.exe would otherwise make Windows
    create (and briefly show) a new console window for every command.

    CREATE_NO_WINDOW is deliberately used instead of hiding a WS_VISIBLE GUI: it
    only affects console applications, so commands that open real GUI windows
    (for example an emulator) are not affected.
    """
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}
