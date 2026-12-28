from pathlib import Path

from contentos import _is_git_work_tree


def test_is_git_work_tree_false_for_plain_directory(tmp_path: Path):
    nested = tmp_path / "app" / "dashboard"
    nested.mkdir(parents=True)
    assert _is_git_work_tree(nested) is False


def test_is_git_work_tree_true_when_parent_has_git(tmp_path: Path):
    nested = tmp_path / "dashboard"
    nested.mkdir()
    (tmp_path / ".git").mkdir()
    assert _is_git_work_tree(nested) is True
