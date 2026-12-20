"""SkillCatalog 测试：frontmatter 渐进加载、技能命中、路径与白名单越界。"""

import os
from pathlib import Path

import pytest

from agentguard.skills import SkillCatalog, SkillCatalogError

ALL_SKILLS = ("security", "dependencies", "unit-test")


def _write_skill(
    root: Path,
    name: str,
    *,
    body: str = "# 正文\n",
    description: str = "测试技能",
    version: str = "1.0",
) -> None:
    skill_dir = root / name
    skill_dir.mkdir(parents=True, exist_ok=True)
    content = f'---\nname: {name}\ndescription: "{description}"\nversion: "{version}"\n---\n{body}'
    (skill_dir / "SKILL.md").write_text(content, encoding="utf-8")


@pytest.fixture
def catalog_root(tmp_path: Path) -> Path:
    root = tmp_path / "skills"
    root.mkdir()
    for name in ALL_SKILLS:
        _write_skill(root, name, body=f"# {name}\n\n正文内容\n")
    return root


@pytest.fixture
def catalog(catalog_root: Path) -> SkillCatalog:
    return SkillCatalog(catalog_root)


def test_metadata_frontmatter_only_and_body_loaded_lazily(catalog_root: Path) -> None:
    tricky_body = "# 安全\n\n---\n这不是合法 YAML: [\n"
    _write_skill(
        catalog_root,
        "security",
        body=tricky_body,
        description="安全技能",
        version="2.0",
    )

    cat = SkillCatalog(catalog_root)

    assert cat.metadata("security") == {
        "name": "security",
        "description": "安全技能",
        "version": "2.0",
    }
    assert cat.load("security") == tricky_body


def test_oversized_body_allowed_at_init_but_rejected_on_load(catalog_root: Path) -> None:
    huge_body = "# 大正文\n" + ("x" * (70 * 1024))
    _write_skill(catalog_root, "unit-test", body=huge_body)

    cat = SkillCatalog(catalog_root)  # 构造阶段只读 frontmatter

    with pytest.raises(SkillCatalogError):
        cat.load("unit-test")


def test_rejects_non_string_metadata(catalog_root: Path) -> None:
    (catalog_root / "dependencies" / "SKILL.md").write_text(
        "---\nname: dependencies\ndescription: 测试\nversion: 1.0\n---\n正文\n",
        encoding="utf-8",
    )

    with pytest.raises(SkillCatalogError):
        SkillCatalog(catalog_root)


def test_load_revalidates_metadata(catalog: SkillCatalog, catalog_root: Path) -> None:
    (catalog_root / "security" / "SKILL.md").write_text(
        '---\nname: security\ndescription: "被修改"\nversion: "1.0"\n---\n正文\n',
        encoding="utf-8",
    )

    with pytest.raises(SkillCatalogError):
        catalog.load("security")


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        ([], ["security"]),
        (["README.md", "src/app.py"], ["security"]),
        (["requirements.txt"], ["security", "dependencies"]),
        (["requirements-dev.txt"], ["security", "dependencies"]),
        (["pyproject.toml"], ["security", "dependencies"]),
        (["web/package.json"], ["security", "dependencies"]),
        (["tests/test_api.py"], ["security", "unit-test"]),
        (["./tests/test_api.py"], ["security", "unit-test"]),
        ([r"tests\test_api.py"], ["security", "unit-test"]),
        (["pkg/tests/test_api.py"], ["security", "unit-test"]),
        (["tests/helpers.py"], ["security"]),
        (["contest/test_api.py"], ["security"]),
        (["src/testing/test_api.py"], ["security"]),
        (
            ["requirements.txt", "tests/test_api.py", "src/main.py"],
            ["security", "dependencies", "unit-test"],
        ),
        ({"pyproject.toml", "tests/test_x.py"}, ["security", "dependencies", "unit-test"]),
    ],
)
def test_select(catalog: SkillCatalog, files: object, expected: list[str]) -> None:
    assert catalog.select(files) == expected


def test_select_does_not_discover_repo_files_or_escape(catalog: SkillCatalog, tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / "tests").mkdir(parents=True)
    (repo / "tests" / "test_auto.py").write_text("def test_x(): pass\n", encoding="utf-8")

    assert catalog.select(["repo/README.md"]) == ["security"]
    assert catalog.select(["../repo/tests/test_auto.py"]) == ["security"]
    assert catalog.select(["/abs/tests/test_auto.py"]) == ["security"]


@pytest.mark.parametrize(
    "name",
    [
        "evil",
        "../security",
        "security/../dependencies",
        "security/SKILL.md",
        "",
        "Security",
        "security ",
    ],
)
def test_load_rejects_non_whitelist(catalog: SkillCatalog, name: str) -> None:
    with pytest.raises(SkillCatalogError):
        catalog.load(name)


def test_constructor_rejects_non_whitelist_entry(catalog_root: Path) -> None:
    extra = catalog_root / "extra"
    extra.mkdir()
    (extra / "SKILL.md").write_text(
        '---\nname: extra\ndescription: "额外"\nversion: "1.0"\n---\n正文\n',
        encoding="utf-8",
    )

    with pytest.raises(SkillCatalogError):
        SkillCatalog(catalog_root)


def test_constructor_rejects_missing_whitelist_skill(catalog_root: Path) -> None:
    (catalog_root / "dependencies" / "SKILL.md").unlink()

    with pytest.raises(SkillCatalogError):
        SkillCatalog(catalog_root)


def _try_symlink(link: Path, target: Path, *, target_is_directory: bool = False) -> None:
    try:
        link.symlink_to(target, target_is_directory=target_is_directory)
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"当前环境无法创建符号链接: {exc}")


def test_rejects_symlinked_skill_directory(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    _write_skill(outside, "security", body="# 外部\n")
    root = tmp_path / "skills"
    root.mkdir()
    for name in ("dependencies", "unit-test"):
        _write_skill(root, name)
    _try_symlink(root / "security", outside / "security", target_is_directory=True)

    with pytest.raises(SkillCatalogError):
        SkillCatalog(root)


def test_rejects_symlinked_skill_file(tmp_path: Path) -> None:
    root = tmp_path / "skills"
    root.mkdir()
    for name in ALL_SKILLS:
        _write_skill(root, name)
    outside_file = tmp_path / "outside.md"
    outside_file.write_text(
        '---\nname: security\ndescription: "外部"\nversion: "1.0"\n---\n正文\n',
        encoding="utf-8",
    )
    target = root / "security" / "SKILL.md"
    target.unlink()
    _try_symlink(target, outside_file)

    with pytest.raises(SkillCatalogError):
        SkillCatalog(root)


def _try_junction(link: Path, target: Path) -> None:
    if os.name != "nt":
        pytest.skip("目录联接仅 Windows 支持")
    import _winapi

    _winapi.CreateJunction(str(target), str(link))


def test_rejects_junction_skill_directory(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    _write_skill(outside, "dependencies", body="# 外部\n")
    root = tmp_path / "skills"
    root.mkdir()
    for name in ("security", "unit-test"):
        _write_skill(root, name)
    _try_junction(root / "dependencies", outside / "dependencies")

    with pytest.raises(SkillCatalogError):
        SkillCatalog(root)


def test_nonselected_body_is_never_decoded(catalog_root):
    path = catalog_root / "unit-test" / "SKILL.md"
    with path.open("ab") as stream:
        stream.write(b"\xff")
    catalog = SkillCatalog(catalog_root)
    assert catalog.select(["SKILL.md", "C:/tests/test_bad.py"]) == ["security"]
    assert "正文" in catalog.load("security")
    with pytest.raises(SkillCatalogError):
        catalog.load("unit-test")
