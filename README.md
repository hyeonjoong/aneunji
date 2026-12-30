# aneunji

A short quiz about your own diff before you merge it. The right answers come from running or reading the code, never from a model.

An agent wrote the change, the tests pass, and you are about to merge. Do you know what it does? In randomized experiments with developers learning a new library, AI use impaired conceptual understanding, code reading and debugging, while some ways of working with AI that kept people thinking preserved learning ([arXiv 2601.20245](https://arxiv.org/abs/2601.20245), abstract). That study did not test quizzes, and neither has this tool been tested for its effect on understanding.

aneunji (Korean for "whether one knows") asks 3 to 7 questions about Python functions that changed.

```text
$ aneunji --files examples/pricing_old.py examples/pricing_new.py --run --seed 1 --count 3
...
2 of 3. What does this call do now?
shipping(2.0, False)

  1. 3
  2. 7
  3. 8
  4. 6

Your answer (1 to 4, c for the code, s to skip, q to stop): 1

The answer is 2: 7
shipping(2.0, False) returns 7. Before this change it returned 3.
You chose 3. This is what the old version did.

pricing_new.py
    16  def shipping(weight: float, express: bool = False) -> int:
    17      cost = 3 if weight < 2 else 7
  > 18      return cost * 2 if express else cost
...
Look at these again before you merge:
  pricing_new.py:18  shipping: shipping(2.0, False) returns 7. Before this change it returned 3.

The questions touched 3 of 3 changed functions.
```

There is no score. It ends with the places to look at again.

Expect few questions from many changes. It asks only about top-level Python functions, and it can run only small ones that take simple values. Methods, classes, async functions, and functions that touch files, the network or objects are not run, so a change made mostly of these gives one or two questions, or none. The last lines say how many changed functions were touched and what was left out.

[Korean README](https://github.com/hyeonjoong/aneunji/blob/main/README.ko.md) | [Design notes (Korean)](https://github.com/hyeonjoong/aneunji/blob/main/docs/planning.ko.md)

## Start

```bash
pip install git+https://github.com/hyeonjoong/aneunji
```

In a git project, on your branch:

```bash
aneunji --run
```

It compares your working folder with the point where the branch left main. Name another branch or commit to compare with that. `--run` executes code from your change on your computer, and aneunji is not a sandbox: do not use it on code you would not run yourself. Add `--page` to answer in the browser: keys 1 to 4 and Enter work, and so does a phone-sized window.

## What it asks

| question | where the answer comes from | needs |
|---|---|---|
| Which call gives a different result after this change? | the old and the new version are both run | `--run` |
| What does this call do now? What if this value is empty? | the new version is run | `--run` |
| Which call raises an error? Which returns True? | the new version is run | `--run` |
| Which test fails if this line is removed? | the line is removed in a copy and your pytest suite is run, twice | `--run-tests` |
| Which function calls this one directly? | read from the source | |
| What is the default for this argument now? Which function changed? | read from the source | |

Without `--run` and `--run-tests` nothing from your project is executed.

Wrong options are checked too. They are what the old version returned, what the code would return with one small edit (`<` instead of `<=`, 6 instead of 7), or the result of another call. If an option equals the right answer, also as 1 and 1.0, or names a parent class of the right error, it is dropped. After you answer, it says where the option you chose came from.

## How it runs code

- `--run` only runs functions that use a short list of harmless operations, built-ins and standard library functions. Files, network, printing, attributes with underscores, global state and unknown names are refused, and the function is listed as left out with the reason.
- Your module is not imported. The function, its helpers and its constants are taken out of the source and run in a separate process with a time limit, in an empty folder.
- Every call runs under two hash seeds. Functions that show the order of a set are refused, and so are results that depend on earlier calls, for example through a list as a default argument.
- `--run-tests` is different: it runs your whole test suite, with everything the tests do, in a temporary copy of the project. Only use it where you would run the tests anyway.

This is not a sandbox. The filter is a list of allowed names, checked before running, and the separate process has the same rights as you. It is meant to keep ordinary code from doing something by accident, and code written to get around it may succeed.

## Questions from a model, checked by running

A model can suggest which calls are worth asking about. It cannot supply the answer. Put one call per line in a file:

```bash
aneunji --run --calls calls.txt
```

Only plain values such as `discount(100, 'gold')` are accepted.

## In your own hook

`--gate` exits with 0 when every question was answered as the code does (or there was nothing to ask), 1 when something is left to look at, and 2 when the quiz could not be made. aneunji does not install a hook. If you want one, put this in `.git/hooks/pre-push` and make it executable:

```sh
#!/bin/sh
exec aneunji --head HEAD --run --gate
```

It reads your answers from the terminal, not from a pipe, and exits with 2 if there is no terminal. It asks about the commit you have checked out, also when you push another branch. An agent that controls a terminal can still answer it, and anyone can skip a hook. It is a habit, not a lock.

## What was tested

- 1,000 invented modules with random edits gave 6,321 questions that need running or reading. Each marked answer and each wrong option was compared with importing the module and calling the function. There were no mismatches. A smaller run of this is part of the test suite.
- 18 standard library modules (textwrap, shlex, statistics and others) with 201 top-level functions, each treated as new code. Most have no type annotations. Only 11 questions that need running came out, about 8 of the functions, and all 11 matched the real module. On code like that, nearly every function is left out.
- A real `git push` with the hook above plus `--run-tests`: wrong answers stopped the push, right answers let it through.
- Claude Haiku wrote 5 calls for the example change, three times. 14 of the 15 were used, and the answers came from running them. One was refused because its function had not changed itself.
- The page was opened in Chrome in light and dark, at desktop and phone width, and answered by keyboard. It made no request outside 127.0.0.1.

It has not been tried with a group of people, so there is no evidence yet that it improves understanding or catches bugs.

## Limits

- Python only. Changed files in other languages are counted and not asked about.
- Only top-level functions. Methods, nested functions, async functions and decorated functions are not asked about. The count of changed functions leaves out classes, async functions and test files. Changed classes and async functions get a line of their own at the end.
- Running needs arguments of simple types: int, float, str, bool, and lists or dicts of these. Annotations or calls in your tests help.
- "Directly calls" means by name. Calls through a method, a re-export or a variable are not claimed either way.
- A function whose result changed only because a helper changed is not asked about by itself.
- At most 12 changed functions are run.
- Functions run under the Python that aneunji is installed in, and under a time limit of 4 seconds.
- The memory limit works on Linux. On Windows and some macOS versions only the time limit applies.
- Functions that hang slow the start: each can cost about 12 seconds. No further function is started after 60 seconds, and the rest are listed as left out.
- It covers a few inputs. Answering everything does not mean the change is correct.

## Similar tools

[Sphinx](https://github.com/parthh01/sphinx), [grip](https://github.com/guilyx/grip) and [PR Quiz](https://github.com/dkamm/pr-quiz) also quiz you on a change. A model writes their questions, so they work in any language and can ask why something was built that way. aneunji asks narrower questions, needs no account and sends nothing anywhere.

## Development

```bash
pip install -e ".[test]"
```

```bash
pytest -n auto
```

For the long comparison, set `ANEUNJI_FUZZ=1000` and run `tests/test_answers.py`.

The core has no dependencies. MIT license.
