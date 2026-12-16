"""What saving an analysis script asks of it: that Python can read it.

The research edition (`tools/script_check.py` @ 53b76e5) runs ruff and reports
style; this edition keeps only its first rule -- a script Python cannot
compile is refused before it is saved, with the line and the reason handed
back to the AI -- and checks it with `compile()`, which needs nothing
installed. Style is never a reason to refuse: nothing here looks at it.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Problem:
    line: int | None
    reason: str

    def for_ai(self, name: str) -> str:
        """One line in the words a fix prompt carries."""
        where = f"line {self.line}" if self.line else "the file"
        return f"{name}, {where}: SyntaxError: {self.reason}"

    def for_student(self) -> str:
        where = f"{self.line}번째 줄" if self.line else "파일"
        return f"AI 가 쓴 코드에 문법 오류가 있어 저장하지 않았습니다({where}: {self.reason})."


def check(text: str, name: str = "analysis.py") -> Problem | None:
    """None when ``text`` compiles; otherwise where and why it does not. Nothing is run."""
    try:
        compile(text, name, "exec", dont_inherit=True)
    except SyntaxError as exc:
        return Problem(exc.lineno, exc.msg or "invalid syntax")
    except ValueError as exc:  # a NUL byte in the source
        return Problem(None, str(exc))
    return None
