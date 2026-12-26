"""The one error type for problems the person at the keyboard can fix."""

from __future__ import annotations


class UserError(RuntimeError):
    """Bad input, a missing file or a missing program.

    The message says what is wrong and what to do about it. The command line prints it
    as one line and exits with code 2 ("could not run"); code 1 is reserved for a check
    that ran and failed.
    """
