# Aborted run 20261128-141132

This run did not complete any case, so it contains NO agent behaviour and is not a baseline.
Cause: the model provider returned HTTP 503 (high demand) on the first call, and the runner
then crashed because no audit file existed yet (a bug, fixed in Phase 3c).
It is kept for transparency. The baseline is a later run.
