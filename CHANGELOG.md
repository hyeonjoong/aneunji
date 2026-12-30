# Changelog

## 0.1.1 (2026-12-30)

- Wrong answers fixed in "Which of these functions calls it directly?". A call to the standard library or an installed package, such as `json.loads`, was counted as a call to a changed function of the same name in a project file such as `app/json.py`. A function was also named as the caller when only a function defined inside it makes the call.
- When two branches share no commit, for example in a shallow clone, the message now says so. It was "git merge-base failed: no message".

## 0.1.0 (2026-12-30)

First release: questions about changed Python functions from running the old and new version, from removing lines under the project's own tests, and from reading callers and defaults. Terminal and local browser page, `--calls` for calls suggested by a person or a model, and `--gate` for use in a hook.
