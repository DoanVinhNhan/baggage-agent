"""Log why a model call failed.

The Agent recovers from many failed calls and then reports only a general error,
so the reason (out of credit, quota, timeout) is logged here, at the source.
"""

import logging
from functools import wraps

from flight_baggage_agent.application.ports.language_model import ModelError

logger = logging.getLogger(__name__)
# The CLIs do not configure logging and already print their own error.
logger.addHandler(logging.NullHandler())


def log_model_failure(call):
    """For adapter methods whose ModelError text never holds a key or a prompt."""

    @wraps(call)
    def logged(*args, **kwargs):
        try:
            return call(*args, **kwargs)
        except ModelError as err:
            logger.warning("model call failed: %s", err)
            raise

    return logged
