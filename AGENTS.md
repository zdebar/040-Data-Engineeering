# Agent instructions

## Test guidelines

Tests describe the observable contract of a module: accepted inputs, returned or persisted results, side effects, and expected failures. Test what a caller can observe rather than implementation details such as whether a particular class or helper exists.

Write test names, docstrings, and comments in English. Keep source-language labels when they are data values used by the application.

### Choosing scenarios

- Include a representative successful case for each important behavior.
- Include meaningful boundaries: empty input, one item, inclusive or exclusive limits, duplicates, or changed data when those cases affect the contract.
- Include invalid or incomplete input when the module promises a clear failure.
- Keep tests deterministic. Use temporary directories for file effects and mocks or fakes for HTTP; never call a live API from a test.
- Assert the outcome that matters to a caller. Avoid tests of internal call order, private helpers, or language and library behavior unless it affects the module's contract.
- Do not add a test just to increase the count. Prefer a small set of independent scenarios that protect real behavior.

### Scenario map in test files

Start each test module with a short `Coverage map` in its module docstring. List the normal, boundary, and failure scenarios and the corresponding test method names. Keep it as an index, not a second explanation of the implementation; update it whenever scenarios or test names change.

### Running tests

Use the Python standard-library test runner:

```powershell
python -m unittest discover -s tests -v
```

Tests must not require network access or modify project data files.
