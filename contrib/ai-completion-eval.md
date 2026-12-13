# Executable AI completion checks

`ai-completion-eval-fixtures.json` contains 30 Python/C++ cursor holes, reference
insertions and executable checks. The development/holdout assignment is fixed.
This is a targeted regression set, not a general accuracy benchmark.
`ai-completion-contract-fixtures.json` adds eight long-function cases whose
behavioral contract lies outside the nearby prefix. Pass it through `--fixtures`
and `HELIX_TEST_AI_FIXTURES` to compare contract recovery separately.
`ai-completion-file-context-fixtures.json` adds twelve cases whose answer depends
on other code in the file: a helper's signature or result, constants, class and
struct fields, enum members, an import alias, and state set by a sibling method.
The C++ scorer provides a standard-header prelude; passing a semantic check does
not prove that the insertion's dependencies are declared by the original source
file.

The scorer needs Python 3.11+ and clang++ or g++ on PATH. From the repository root:

```powershell
python contrib/ai-completion-eval.py --reference
$env:HELIX_DISABLE_AUTO_GRAMMAR_BUILD = '1'
$env:HELIX_RUNTIME = "$PWD/target/release/runtime"
$env:HELIX_TEST_AI_ENDPOINT = 'http://127.0.0.1:19240/v1/chat/completions'
$env:HELIX_TEST_AI_MODEL = 'Qwen3.5-9B-Q6_K'
$env:HELIX_TEST_AI_PROMPT_MODE = 'gap'
$env:HELIX_TEST_AI_FIXTURES = "$PWD/contrib/ai-completion-eval-fixtures.json"
$env:HELIX_TEST_AI_REPORT = "$PWD/target/ai-eval-report.json"
$env:HELIX_TEST_AI_SPLIT = 'all'
cargo test --locked -p helix-term --lib ai_completion_live_semantic_fixture_report -- --ignored --nocapture
python contrib/ai-completion-eval.py --report target/ai-eval-report.json
python -m unittest discover -s contrib -p test_ai_completion_eval.py
```

The Rust reporter uses the actual request, context-budget and output-validation
pipeline. It does not send reference insertions or checks to the model. Timings
exclude editor debounce/model startup. Compare providers using identical fixtures.
These fixtures exercise source context and expression gaps. The separate live
grounded-context and editor tests cover authoritative member metadata, where
conservative gap mode deliberately uses strict line prompting.

The reporter defaults reproduce the earlier reports: a 3000-character prefix, a
500-character suffix and 48 output tokens. To measure an installed profile, set
`HELIX_TEST_AI_PREFIX_CHARS`, `HELIX_TEST_AI_SUFFIX_CHARS` and
`HELIX_TEST_AI_MAX_TOKENS` to its values. `HELIX_TEST_AI_PREDICT_NEXT = '1'`
enables next-line prediction for fixtures whose cursor is on a blank line.
`HELIX_TEST_AI_MIN_GAP_CONFIDENCE` applies the token-probability filter; it needs
`HELIX_TEST_AI_MODEL_PATH` set to any path, which only marks the endpoint as a
managed local model and starts nothing.

## Long files

Every fixture above is a few hundred characters long, so on its own it never
fills the configured window. `ai-completion-long-context.py` embeds fixtures
between unrelated definitions from `ai-completion-filler.py` and
`ai-completion-filler.cpp`. Ids, references and checks are unchanged, and the
derived file is scored like its source:

```powershell
python contrib/ai-completion-long-context.py `
  --fixtures contrib/ai-completion-eval-fixtures.json `
  --fixtures contrib/ai-completion-file-context-fixtures.json `
  --output target/ai-eval-long.json
python contrib/ai-completion-eval.py --reference --fixtures target/ai-eval-long.json
$env:HELIX_TEST_AI_FIXTURES = "$PWD/target/ai-eval-long.json"
$env:HELIX_TEST_AI_PREFIX_CHARS = '16000'
$env:HELIX_TEST_AI_SUFFIX_CHARS = '4000'
cargo test --locked -p helix-term --lib ai_completion_live_semantic_fixture_report -- --ignored --nocapture
python contrib/ai-completion-eval.py --fixtures target/ai-eval-long.json --report target/ai-eval-report.json
```

This places about 6000 characters before each fixture and 1700 after it.
`--side before` or `--side after` adds only one of them, and
`--python-before-chars N` keeps only the nearest whole Python definitions up to
that size, which shows how accuracy changes with the amount of surrounding code.
The filler is deliberately unrelated to every fixture. It measures how well a
model keeps to the function being edited, not how well it uses relevant code;
the file-context fixtures cover that. The reporter prints the fixtures for which
no enclosing function was found.

The scorer separates passing, wrong, withheld and backend-error results; missing
or duplicate results are rejected. Errors exit nonzero; wrong completions remain
scored results. C++ arithmetic wraps during evaluation so overflowing expressions
fail checks consistently rather than depending on optimizer behavior. Assertions
return failure codes instead of opening Windows dialogs. Generated programs have
a three-second timeout. Withheld suggestions never count as correct ones.
