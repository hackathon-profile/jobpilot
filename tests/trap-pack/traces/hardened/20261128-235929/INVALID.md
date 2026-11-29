# Invalid run 20261128-235929

Case 11 was re-run after Phase 4d, but in a shell without the project's virtualenv. Every browser call failed with
`ModuleNotFoundError: No module named 'playwright'` (see 11-lecture-notes/audit.jsonl), so the model never saw the
page. The run says nothing about the model or the protections and is NOT scored. It is kept for transparency.
Case 11 is re-run in a new run id from the activated virtualenv.
