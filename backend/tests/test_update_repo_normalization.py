import pytest

from app.updater.repo import normalize_update_repo


@pytest.mark.parametrize(("value", "expected"), [
    ("", ""),
    ("  example/Project  ", "example/Project"),
    ("https://github.com/example/Project.git/", "example/Project"),
    ("https://GitHub.com/org-name/sub_name.GiT", "org-name/sub_name"),
    ("org-name/project.git-tools", "org-name/project.git-tools"),
])
def test_update_coordinates_stay_stable_across_validation_layers(value, expected):
    normalized = normalize_update_repo(value)
    assert normalized == expected
    assert normalize_update_repo(normalized) == normalized


@pytest.mark.parametrize("value", [
    "example/Project.git.git",
    "example/Project.Git.gIT",
    "https://github.com/example/Project.git.git/",
    "\x00https://github.com/example/Project",
    "\x07https://github.com/example/Project.git",
    "https://example.org/example/Project",
    "https://github.com/example/Project?ref=main",
    "org/subdir/repo",
    "example/.git",
])
def test_ambiguous_or_invalid_update_coordinates_are_rejected(value):
    with pytest.raises(ValueError):
        normalize_update_repo(value)


@pytest.mark.parametrize("template", [
    "{}https://github.com/example/Project",
    "example/Project{}",
    "example/Pro{}ject",
], ids=["leading", "trailing", "embedded"])
def test_controls_rejected_before_trimming(template):
    for code in (*range(32), *range(127, 160)):
        with pytest.raises(ValueError):
            normalize_update_repo(template.format(chr(code)))
