# tmt-cli

Command Line Interface for Task Management Tools

## Quick start

```bash
python3 -m pip install pyyaml

git clone https://github.com/Task-Management-Tools/tmt-cli.git
alias tmt='python3 ~/path/to/tmt-cli/tmt.py'
```

Run from anywhere inside a problem directory. `tmt` searches upward from the current directory to find `problem.yaml`.

## Requirements

- Python `>=3.10`
  - `pyyaml` python package
- `make`
  - `tmt` assumes that GNU Make is used, so if you're on macOS please take care of that (e.g. add `MAKE=gmake`).
- C++ toolchain for `.cpp` and `.cc` sources (e.g. `g++`)
  - It is required for compiling the ICPC-style default checker

Recommended toolchains:

- C toolchain for `.c` sources (e.g. `gcc`)
- Java toolchain for `.java` and `.kt` sources (e.g. `openjdk`)
- Kotlin toolchain for `.kt` sources (e.g. `kotlinc`)

Technically, all of these toolchains are optional for TMT, but you would not be able to use
some languages if the corresponding toolchains are not available.

Optional environment variables:

- `MAKE` to override the `make` executable
- `PYTHON` to override the `python3` executable
- `CC` to override the `gcc` executable
- `CXX` to override the `g++` executable
- `JAVA`, `JAVAC`, `JAR`, and `JAVAP` to override the `java`, `javac`, `jar`, and `javap` executables
- `CFLAGS`, `CXXFLAGS`, `JAVACFLAGS`, `KOTLINCFLAGS`

## Directory structure

```
problem-root/
├── problem.yaml
├── compiler.yaml
├── recipe
├── verdicts.yaml
├── include/
│   └── headers used by generator/validator/checker, e.g. testlib.h
├── generator/
│   ├── manual/
│   └── *.c, *.cpp, *.cc, *.py, *.java, *.kt
├── validator/
│   └── *.c, *.cpp, *.cc, *.py, *.java, *.kt
├── solutions/
│   └── reference/incorrect solutions
├── checker/ (optional)
├── interactor/ (interactive only)
├── statement/
│   └── all statement-related files
├── testcases/ (auto generated)
│   ├── hash.json
│   └── summary
├── logs/ (auto generated)
└── sandbox/ (auto generated)
```

## Commands

- `tmt gen` compiles the required binaries and generates testcases based on `recipe`.
  - `[--verify-hash]` regenerates testcases and compares testcase SHA-256 hashes to existing `testcases/hash.json`. Aborts if `hash.json` doesn't exist or the hashes are different.
    - The `hash.json` file will be generated (or overwritten) if `--verify-hash` is not specified.
    - We recommend tracking `hash.json` in git (or any VCS you're using).
  - `[-r|--show-reason]` prints generator/validator/checker failure reasons verbosely.
- `tmt invoke solutions/correct.cpp` compiles the submission `solutions/correct.cpp` and runs it against the generated testcases.
  - `[-r|--show-reason]` prints submission failure reasons verbosely.
  - `[-t|--testset <name>]` only runs the testcases in the testset or subtask `<name>`, including everything it `@include`s (transitively). Can be given multiple times (e.g. `-t subtask1 -t subtask3`) to run several of them.
  - `[--skip-testset <name>]` skips the testcases of the testset or subtask `<name>` itself (not of what it `@include`s), and runs all the others. Can also be given multiple times. It cannot be used together with `-t`.
  - With either option, skipped testcases are shown as `SKIP`, and so is any subtask or testset (and the overall result) that contains a skipped testcase.
- `tmt clean` removes generated testcases, logs, sandbox, and compiled binaries.
  - `[-y|--yes]` skips confirmations.
- `tmt export output.zip` exports the generated testcases to `output.zip`.
  - The format is determined by `problem.yaml:judge_convention` and currently only `icpc` is supported.
- `tmt verify` checks for potential issues.
  - `tmt verify` or `tmt verify all` runs all available verification checks.
  - `tmt verify config` checks for configuration errors, such as missing validators or invalid settings.
  - `tmt verify verdicts [-s|--solutions <solution-filename>]` verifies that solutions in `solutions/` produce their expected outcomes as specified in [`verdicts.yaml`](#verdictsyaml). **Run `tmt gen` before this command to ensure testcases are up-to-date.**

## `problem.yaml`

### Examples

Example: A + B Problem (ICPC, batch, default checker)

```yaml
title: A + B Problem
short_name: aplusb
description: A + B Problem

# these two fields must start with .
input_extension: .in
output_extension: .out

judge_convention: icpc
problem_type: batch

validator:
  type: default

solution:
  type: default
  time_limit: 1000 ms
  memory_limit: 1 GiB
  output_limit: unlimited

answer_generation:
  type: solution
  filename: sol.cpp

compile_time_limit: 60 s
compile_memory_limit: unlimited

tmt_version: 0.1.0
```

Brief explanation:

- `input_extension` and `output_extension` specify the extension of the generated testcase files.
- `solution.time_limit` accepts `ms` or `s`.
- `solution.memory_limit` accepts `M`, `MiB`, `G`, or `GiB`.
  - Note that `M` = `MiB` and `G` = `GiB`.
- `solution.output_limit` accepts the same units or `unlimited`.
- `answer_generation.filename` specifies what the reference solution is.

For other examples, please check the `examples/` folder in this repository.

| Example                    | Type                 | Details                        |
|----------------------------|----------------------|--------------------------------|
| `examples/icpc/add/`       | `icpc + batch`       | default checker                |
| `examples/icpc/different/` | `icpc + batch`       | default checker                |
| `examples/icpc/floatadd/`  | `icpc + batch`       | default checker with arguments |
| `examples/icpc/revadd/`    | `icpc + batch`       | custom checker                 |
| `examples/icpc/guess/`     | `icpc + interactive` | interactor                     |
| `examples/icpc/bitflip/`   | `icpc + multi-pass`  | multi-pass (non-interactive)   |

### Specification

You may refer to the [**specification**](./docs/problem-yaml.md) for all available configs.

## `compiler.yaml`

### Example

```yaml
cpp:
  flags: ["-std=gnu++20", "-O2", "-Wall", "-Wextra", "-Wshadow", "-Wconversion"]
java:
  flags: ["-encoding", "utf8"]
kotlin:
  flags: []
```

- Specify additional flags to add to all compile commands for each language. Defaults to empty.
- You can use the `CXXFLAGS`, `JAVACFLAGS`, and `KOTLINCFLAGS` environment variables to temporarily override them.
  - Example: `CXXFLAGS="-fsanitize=undefined" tmt invoke some.cpp`
  - Notice that by default `tmt` may add some additional flags to mitigate some platform-dependent issues, but if you specified `CXXFLAGS`, `tmt` won't do that for you.

## `verdicts.yaml`

`verdicts.yaml` specifies the expected behavior of solutions in the `solutions/` directory. It is used by `tmt verify` to validate solution outcomes and by `tmt export` for categorization.

### Example

```yaml
- filename: model-solution.cpp
  verdict: accepted
- filename: partial-solution.cpp
  verdict: partial
  except:
    - subtask: [s1, s2]
      verdict: accepted
      score: 1.0
    - subtask: s3
      verdict: [wrong-answer, time-limit-exceeded]
      score:
        min: 0.2
        max: 0.8
- filename: wrong-solution.cpp
  verdict:
    must: wrong-answer
    never: [accepted, time-limit-exceeded]
```

### Fields

- `filename`: Path to the solution relative to the `solutions/` directory.
- `verdict`: The expected verdict (see [Verdict Rule Syntax](#verdict-rule-syntax)).
- `score`: (Optional) Expected score (see [Score Range Syntax](#score-range-syntax)).
- `judge_verdict`: (Optional) The verdict category used by `tmt export`. If omitted, exporters may infer it from the `verdict` field. This should be a string and will be parsed by the exporter directly, without any alias translation.
- `except`: (Optional) A list of subtask-specific expectations that override the top-level defaults.
  - `subtask`: A subtask name or a list of subtask names.
  - `verdict`: Expected verdict(s) for these subtasks.
  - `score`: (Optional) Expected score range for these subtasks.

Each subtask may appear in only one `except` entry. For subtasks listed in `except`, the subtask-specific `verdict` and `score` are verified. Subtasks not explicitly mentioned in `except` default to the top-level `verdict` and `score` requirements. If subtasks are defined in the problem, `tmt verify` checks them individually and does **not** verify the overall outcome; otherwise, it checks the overall outcome with the top-level `verdict` and `score`.

### Verdict Rule Syntax

A verdict rule defines which outcomes are acceptable. It can be specified in several formats:

1.  Simple String: `verdict: accepted`
    - The solution *must* result in this verdict.
      It is equivalent to `must: accepted`.
2.  List of Strings: `verdict: [accepted, partial]`
    - The solution *must* result in one of these verdicts.
      It is equivalent to `must: [accepted, partial]`.
3.  Rule Object:
    - `must`: A verdict or list of verdicts. At least one must be achieved.
    - `never`: A verdict or list of verdicts. None of these are allowed.

- `must` must contain at least one verdict.
- If `must` contains `accepted`, no other verdicts are allowed.
- If `must` contains `partial`, only `accepted` and `partial` are allowed.
- All verdicts not listed in `never` are otherwise allowed.
- "Judge Error" is not allowed by default.

### Score Range Syntax

1.  Simple Number: `score: 1.0`
    - Equivalent to `exact: 1.0`.
2.  Range Object:
    - `min`: (Optional) Minimum acceptable score (inclusive).
    - `max`: (Optional) Maximum acceptable score (inclusive).
    - `exact`: (Optional) Exact required score. This field and `min`/`max` should not be used at the same time.

### Recognized Verdicts

You can use the following aliases (case-**sensitive**):

- Accepted: `accepted`, `AC`, `correct`
- Wrong Answer: `wrong-answer`, `WA`, `incorrect`
- Time Limit Exceeded: `time-limit-exceeded`, `time-limit`, `timeout`, `TLE`
- Runtime Error: `runtime-error`, `run-time-error`, `RE`, `RTE`
- Partially Correct: `partial`, `PC`
- Output Limit Exceeded: `output-limit-exceeded`, `output-limit`, `OLE`

For the kebab-case names, using snake_case (e.g. `wrong_answer`) is also allowed.


## Recipe syntax

`recipe` defines how to generate testcases. Lines are either commands (starting with `@`) or generator commands.

### Example

```text
@global-validation myvalidator

@testset samples
manual s1.in
manual s2.in

@testset handmade
print 30 11 | swap
print 30 22 | swap
print 47 24
print 2147483647 1
print 2147483647 2147483647
manual 1.in
```

- Generator executables, like `print` or `swap`, are resolved in `generator/` subfolder.
  - For instance, `tmt` will use the compiled version of `generator/print.cpp` for `print` (or `print.py`, if you're using python)
- `tmt` will take the standard output of the generator executable as the testcase input.
  - The testcase output would typically be generated by running the reference solution against the inputs.
- `manual <input>` uses a file from `generator/manual/` as the testcase input.
- Testcases are named as `<testset-index>-<testset-name>-<testcase-index>`, with zero-padding based on counts.

### Basic `@` commands

- `@testset <name>` starts a new testset.
- `@global-validation <executable ...>` adds a validator for all testcases.
  - The validator executable is resolved in `validator/` subfolder.
  - In this example, `@global-validation myvalidator` means that all testcases should pass the validation of `validator/myvalidator.cpp`
  - Note that in ICPC convention, validators must exit with code `42` to pass.
- `@validation <executable ...>` adds a validator for the current testset or subtask.

### Advanced usage

- `@subtask <name> <score>` starts a new subtask. If test lines appear inside a subtask, an independent testset is created with the same name.
  - Note that the names of testsets and subtasks should be distinct.
  - The difference from "testset": subtasks have scores, and subtasks can `@include` testsets or other subtasks.
- `@description <text>` sets description for the current testset or subtask.
- `@include <testset-or-subtask>` includes a testset or all testsets from another subtask into the current subtask.
- `@constant <NAME> <value>` defines a constant that could be used afterwards.
  - For instance, `@constant MAXN 10000` defines `MAXN` that could be referred as `${MAXN}` in later lines.
- `@extra-file <NAME> <.ext>` creates an extra file with the filename `<testcase-name><.ext>` for each testcase in the current testset or subtask. This enables generators to externally store auxiliary information for their generated testcases.
  - For instance, using `@extra-file FIGURE .png` allows generators to generate corresponding visualizations along with the test cases.
  - Note that generators are responsible for opening these files. Users should pass the filenames by including the defined constant in the generation command (e.g., `my-generator --figure=${FIGURE}`).
- `manual <input> <output>` (`manual` but with an additional argument `<output>`) forces the testcase output to a file from `generator/manual/` and marks it as forced output for checker rules.
- Piped sequences
  - A generator command can be a shell-like pipeline sequence of executables, split by `|`. (e.g. `step1 args1 | step2 args2`)
  - The previous command's output will be the next command's input.
  - The last command's stdout will be used.
  - Validation commands do not support pipes.

## Contributing

See [developer documentation](docs/developer.md).

## License

The default validator from the [Kattis problemtools](https://github.com/Kattis/problemtools) package is included, licensed under the MIT license. See [icpc_default_validator.cc](internal/steps/checker/default_checkers/icpc_default_validator.cc).
