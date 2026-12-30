"""The quiz in a terminal."""

from __future__ import annotations

from .questions import Question, Quiz


def clean(text: str) -> str:
    """Code can hold control characters that would change what a terminal or a page shows."""
    return "".join(c if c.isprintable() or c == "\n" else "    " if c == "\t" else c.encode("unicode_escape").decode("ascii") for c in text)


def code_lines(question: Question, mark: bool) -> list[str]:
    width = len(str(question.code[-1][0])) if question.code else 1
    return [f"  {'>' if mark and n == question.line else ' '} {n:>{width}}  {clean(line)}".rstrip() for n, line in question.code]


def look_again(quiz: Quiz, given: list[int | None]) -> list[str]:
    """What to look at before merging. No score: the point is the code, not the person."""
    lines = []
    for question, choice in zip(quiz.questions, given, strict=True):
        if choice != question.answer:
            lines.append(f"{question.path}:{question.line}  {question.function}: {question.why if choice is not None else 'not answered'}")
    return [clean(line) for line in lines]


def coverage(quiz: Quiz) -> list[str]:
    lines = [f"The questions touched {quiz.asked_about} of {quiz.changed} changed functions."] if quiz.changed else []
    lines += [f"Left out: {name}, {reason}." for name, reason in quiz.left_out]
    return [clean(line) for line in [*lines, *quiz.notes]]


def ending(quiz: Quiz, given: list[int | None]) -> str:
    again = look_again(quiz, given)
    head = ["Look at these again before you merge:", *(f"  {line}" for line in again)] if again else ["Nothing from this quiz to look at again."]
    return "\n".join([*head, "", *coverage(quiz)])


def ask(quiz: Quiz, read, write) -> list[int | None]:
    """Ask every question. read() returns a line, or raises EOFError when there is nobody to answer."""
    given: list[int | None] = [None] * len(quiz.questions)
    for index, question in enumerate(quiz.questions):
        write(f"\n{index + 1} of {len(quiz.questions)}. {clean(question.prompt)}\n")
        for number, option in enumerate(question.options, 1):
            write(f"  {number}. {clean(option.text)}")
        while given[index] is None:
            write(f"\nYour answer (1 to {len(question.options)}, c for the code, s to skip, q to stop): ")
            try:
                reply = read().strip().lower()
            except EOFError:
                return given
            if reply == "q":
                return given
            if reply == "s":
                break
            if reply == "c":
                write("\n".join(code_lines(question, mark=False)))
            elif reply.isascii() and reply.isdigit() and 1 <= int(reply) <= len(question.options):
                given[index] = int(reply) - 1
        choice = given[index]
        right = question.options[question.answer]
        if choice == question.answer:
            write(f"\nYes. {clean(question.why)}")
        else:
            write(f"\nThe answer is {question.answer + 1}: {clean(right.text)}\n{clean(question.why)}")
            if choice is not None and question.options[choice].note:
                write(f"You chose {clean(question.options[choice].text)}. {clean(question.options[choice].note)}")
        write(f"\n{clean(question.path)}\n" + "\n".join(code_lines(question, mark=True)))
    return given
