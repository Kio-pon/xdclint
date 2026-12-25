# Contributing

The most useful report is a wrong result. Please include the shortest `.xdc`
and HDL source that shows it, the command you ran, and, if you have it, what
Vivado says about the same files.

To work on the code you need [uv](https://docs.astral.sh/uv/):

```
uv run pytest
uv run ruff check
uv run ruff format
```

Some tests compare the Tcl reader with a real interpreter. They are skipped if
`tclsh` is not installed.

Rules for changes:

- Every fix or new rule comes with a test.
- When something cannot be evaluated, skip the check and add a note that says
  why. A false alarm is worse than a missed one.
- Say where a claim about Vivado comes from: a page in UG903 or UG835, or a log.
- No runtime dependencies.
