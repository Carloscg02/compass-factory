"""What holds for the whole suite."""

import os

# If an agent with early feedback runs these tests, their checks are not part of its own record.
os.environ.pop("KBAND_CHECKS", None)
