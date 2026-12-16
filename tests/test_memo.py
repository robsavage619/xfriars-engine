"""The editor memo template and its checks."""

from __future__ import annotations

from typer.testing import CliRunner

from padres_analytics import cli
from padres_analytics.study import memo


def filled(**changes: str) -> str:
    values = dict.fromkeys(memo.FIELDS, "Something plain.")
    values["Denominator and dates"] = "212 PA, 2026-04-01 to 2026-06-01."
    values.update(changes)
    return "".join(f"## {k}\n\n{v}\n\n" for k, v in values.items())


def test_blank_template_fails_every_field() -> None:
    assert len(memo.check(memo.template())) == len(memo.FIELDS)


def test_filled_memo_passes() -> None:
    assert memo.check(filled()) == []


def test_refusals() -> None:
    assert memo.check(filled(**{"Denominator and dates": "Since 2026-04-01."}))
    assert memo.check(filled(**{"What changed": "He improved because of the coach."}))
    assert not memo.check(
        filled(**{"What changed": "Because of X.", "Causal design": "Matched controls."})
    )
    assert not memo.check(filled(**{"Question": "Is it because of the coach?"}))
    assert memo.check(filled(**{"Next check": "word " * memo.MAX_WORDS}))


def test_cli(tmp_path) -> None:
    path = tmp_path / "memo.md"
    run = CliRunner()
    assert run.invoke(cli.app, ["lab", "memo-new", str(path)]).exit_code == 0
    assert run.invoke(cli.app, ["lab", "memo-new", str(path)]).exit_code != 0
    assert run.invoke(cli.app, ["lab", "memo-check", str(path)]).exit_code == 1
    path.write_text(filled())
    assert run.invoke(cli.app, ["lab", "memo-check", str(path)]).exit_code == 0
