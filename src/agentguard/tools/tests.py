import re


def test_location(text):
    found = re.findall(r'File "/src/([^"\r\n]+)", line (\d+)', text)
    return [f"{file}:{line}" for file, line in found if file.startswith("tests/")][:4]


def has_tests(files):
    return any(name.startswith("tests/test_") and name.endswith(".py") for name in files)
